"""读取 docs/latest.json，向飞书群发一张简报卡片，附分享页链接。只用标准库。"""
import base64, hashlib, hmac, json, os, sys, time, urllib.request
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

CST = timezone(timedelta(hours=8))
now = datetime.fromisoformat(os.environ["NOW"]) if os.environ.get("NOW") else datetime.now(CST)
# 2026-11-03：GitHub 的定时任务可能大幅延迟（11-02 19:50 那次拖到 11-03 04:53 才跑）。
# 定时触发时，按「本该推送的那个晚上」判断数据是否最新：中午以前跑的，算前一个工作日晚上的那次。
scheduled = os.environ.get("GITHUB_EVENT_NAME", "schedule") == "schedule"
slot = now.date()
# 2026-12-11：12-10 19:50 那次拖到 12-11 12:47 才跑，按旧规则（中午以前才算前一晚）被当成 12-11 的，
# 发了一张「12-11 没有新数据」。定时任务不可能提前跑，所以当天 19:30 以前跑的，一律算上一个工作日晚上的那次。
if scheduled and now.time() < datetime.strptime("19:30", "%H:%M").time():
    slot -= timedelta(days=1)
    while slot.weekday() >= 5:
        slot -= timedelta(days=1)
today = os.environ.get("TODAY") or slot.isoformat()
slot_time = datetime.combine(slot, datetime.min.time(), tzinfo=CST).replace(hour=19, minute=50)
late_note = (f"\n<font color='grey'>GitHub 定时任务延迟，本条实际发出于 {now:%m-%d %H:%M}。</font>"
             if scheduled and (now - slot_time) > timedelta(hours=1) else "")
repo = os.environ.get("GITHUB_REPOSITORY", "owner/repo")
owner, name = repo.split("/")
page = os.environ.get("PAGES_URL", "").strip() or f"https://{owner.lower()}.github.io/{name}/"

d = json.load(open("docs/latest.json", encoding="utf-8"))
m = d.get("market", {})
fmt = lambda v: "—" if v is None else f"{v:+.1f}%"

catchup = os.environ.get("CATCHUP", "").strip() in ("1", "true", "yes")
pushed = os.environ.get("PUSHED", "").strip() in ("1", "true", "yes")
if pushed and not catchup:
    late_note = ""

# 定时任务只做兜底：这个晚上已经有一次本机触发的推送成功了，就不再发
if scheduled and not os.environ.get("DRY_RUN"):
    try:
        since = datetime.combine(slot, datetime.min.time(), tzinfo=CST).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        req = urllib.request.Request(
            f"https://api.github.com/repos/{repo}/actions/runs?event=workflow_dispatch&status=success&created=%3E%3D{since}&per_page=5",
            headers={"Authorization": f"Bearer {os.environ.get('GH_TOKEN', '')}", "Accept": "application/vnd.github+json", "User-Agent": "vstock-brief"})
        done = json.loads(urllib.request.urlopen(req, timeout=20).read().decode()).get("total_count", 0)
        if done:
            print(f"{slot} 已由本机触发推送过 {done} 次，定时任务跳过")
            sys.exit(0)
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001
        print("查询推送记录失败，照常推送：", e)

if d["date"] != today and not catchup and not pushed:
    title, tmpl = f"vstock 简报 · {today} 没有新数据", "grey"
    body = (f"{today} 的简报还没有上传，网页上最新一期仍是 **{d['date']}**。\n"
            f"可能是非交易日，或者本机的每日流程没有跑完（电脑没开机、网络不通）。" + late_note)
else:
    title, tmpl = f"vstock 收盘简报 · {d['date']}" + ("（补推）" if catchup else ""), {"防守观望": "orange", "台风预警": "red"}.get(m.get("tone"), "blue")
    head = ([f"**今日盘面：{m['scene']}**　{m.get('sceneNote', '')}",       # 2026-11-27：盘面和风险档位分两行
             f"**风险档位：{m['riskLevel']}**　{m.get('riskWhy', '')}" + (f"\n解除：{m['riskRelease']}" if m.get("riskRelease") else "")]
            if m.get("scene") else [f"**定调：{m.get('tone', '—')}**　{m.get('toneNote', '')}"])
    lines = head + [
             f"恐贪 **{m.get('fg', '—')}**（{m.get('fgLabel', '')}）　股债性价比 **{m.get('bond', '—')}°C**（{m.get('bondLabel', '')}）　美股风险层 {m.get('usRed', '—')} 红"]
    if d["radar"]:
        lines.append("\n**动量雷达**")
        for r in d["radar"][:8]:
            tag = "　例行公告" if r.get("routine") else ""
            lines.append(f"- {r['name']} {r['code']}　{fmt(r['chg'])}　量 {r['rvol']}x　{r['hits']}{tag}")
    a = [s for s in d.get("swing") or [] if s["grade"] == "A"]
    if d.get("swing"):                                   # 2026-12-14 突破停用后不再出现
        lines.append(f"\n**突破** A {len(a)} · B {len(d['swing']) - len(a)}")
    for s in a:
        lines.append(f"- {s['name']} {s['code']}　{s['status']}　触发 {s['trigger']}　止损 {s['stop']}")
    p = d.get("paper")      # 信号台（模拟交易），2026-11-25 加入；与 vstock/share.py 的 paper_lines 写法一致
    if p:
        f = lambda v: "—" if v is None else f"{v * 100:+.1f}%"
        lines.append(f"\n**信号台 · 模拟 100 万**　总值 {p['equity'] / 1e4:.1f} 万（{f(p['ret'])}，今日 {p['day']:+,.0f} 元）")
        lines.append(f"仓位 {(p.get('exposure') or 0) * 100:.0f}% / 上限 {(p.get('cap') or 0) * 100:.0f}%　行情阶段 {p.get('stage') or '—'}")
        lines.append("　".join(f"{s['name']} {s['equity'] / 1e4:.1f} 万（{f(s['ret'])}，持 {s['open']}）" for s in p["sleeves"]))
        if p["buys"]:
            lines.append("明日买：" + "；".join(f"[{o['sleeve']}] {o['name']}" for o in p["buys"][:6]) + ("…" if len(p["buys"]) > 6 else ""))
        if p["sells"]:
            lines.append("明日卖：" + "；".join(f"[{o['sleeve']}] {o['name']}（{(o['text'] or '').split('：')[-1]}）" for o in p["sells"][:6]))
    if d.get("t3"):
        t = d["t3"]
        lines.append(f"\n雷达 T+3：{t['n']} 条样本，平均 {fmt(t['avg'])}，胜率 {t['win']}%")
    lines.append("\n<font color='grey'>候选清单和模拟账户，不是买入建议。A 股 T+1。</font>" + late_note)
    body = "\n".join(lines)

card = {"config": {"wide_screen_mode": True},
        "header": {"title": {"tag": "plain_text", "content": title}, "template": tmpl},
        "elements": [{"tag": "markdown", "content": body},
                     {"tag": "action", "actions": [{"tag": "button", "type": "primary",
                       "text": {"tag": "plain_text", "content": "打开完整简报"},
                       "url": page + ("&" if "?" in page else "?") + f"v={d['date']}"}]}]}  # 2026-12-07：绕过 Pages 缓存

if os.environ.get("DRY_RUN"):
    print(title); print(body); print(page); sys.exit(0)
url = os.environ.get("FEISHU_WEBHOOK", "").strip()
if not url:
    sys.exit("没有配置仓库 Secret：FEISHU_WEBHOOK")
if urlparse(url).scheme != "https" or urlparse(url).hostname not in ("open.feishu.cn", "open.larksuite.com"):
    sys.exit("FEISHU_WEBHOOK 不是飞书地址")
msg = {"msg_type": "interactive", "card": card}
secret = os.environ.get("FEISHU_SECRET", "").strip()
if secret:
    ts = str(int(time.time()))
    msg["timestamp"] = ts
    msg["sign"] = base64.b64encode(hmac.new(f"{ts}\n{secret}".encode(), b"", hashlib.sha256).digest()).decode()
req = urllib.request.Request(url, data=json.dumps(msg, ensure_ascii=False).encode(), headers={"Content-Type": "application/json"})
resp = json.loads(urllib.request.urlopen(req, timeout=20).read().decode())
code = resp.get("code", resp.get("StatusCode"))
print("飞书返回", code, resp.get("msg") or resp.get("StatusMessage"))
sys.exit(0 if code == 0 else 1)
