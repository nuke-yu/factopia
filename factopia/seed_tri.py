# flake8: noqa
"""三市场（HK / UK / FR）通用信号种子：走真实审批链产出 active 信号，用于验证模拟盘接入逻辑。

与 seed_e2e 的差异：不写任何行情，直接使用现有真实标准化行情（runtime/data/standardized/<市场>.parquet）
与可信度检查留下的完整数据（runtime/validate/data/<市场>/daily_pv.h5），只补运行产物
（run.json / rounds.json / report.md），再走真实 approval.submit() + 逐步 approval.act()，
获批市场 [hk, uk, fr] 各生成一个信号版本（<研究>.v1.<市场>，state=active、production=True）。

宿主机只负责放置本文件；在 runner 容器内执行：python -m factopia.seed_tri
幂等：运行产物总是重生成（内容确定）；审批只在信号还不是 active 时走一遍。
"""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from factopia import approval, rules, signals

RUNTIME = approval.RUNTIME
BY = "三市场种子脚本"
RESEARCH_ID, VERSION = "tri_market_momentum_reversal", 1
MARKETS = ["hk", "uk", "fr"]
MARKET_ZH = {"hk": "香港", "uk": "英国", "fr": "法国"}
REF_START, REF_END = "2026-01-02", "2026-06-30"          # 参照期 = run.json 的测试期
TITLE = "三市场通用的波动调整动量+短期反转信号（HK/UK/FR）"

FACTOR_CODE = '''import pandas as pd

df = pd.read_hdf("daily_pv.h5", key="data")
close = df["$close"].unstack("instrument")
mom = {sign}close / close.shift({window}) - 1.0
s = mom.stack()
s.index.names = ["datetime", "instrument"]
s = s.sort_index()
s.to_hdf("result.h5", key="data")
'''


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def run_id(m: str) -> str:
    return f"seed_tri_{m}"


# ---------------------------------------------------------------- 1. 运行产物（run.json / rounds.json / 报告）

def seed_run(m: str) -> None:
    d = RUNTIME / "results" / "runs" / run_id(m)
    d.mkdir(parents=True, exist_ok=True)
    # 无 price_source 键 → sources.of_run 返回 None → 真实行情（可接入模拟盘）
    (d / "run.json").write_text(json.dumps({
        "run_id": run_id(m), "market": m, "horizon": 20,
        "settings": {"test_start": REF_START, "test_end": REF_END},
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    factors = [
        {"name": "mom20", "description": "20 日动量（价格连续性）", "formulation": "close / close.shift(20) - 1.0",
         "code": FACTOR_CODE.format(window=20, sign=""), "kind": "price_volume", "dataset": "daily_pv",
         "source": "三市场种子（演示）", "simulated": False},
        {"name": "reversal5", "description": "5 日反转（短期均值回复）", "formulation": "-(close / close.shift(5) - 1.0)",
         "code": FACTOR_CODE.format(window=5, sign="-"), "kind": "price_volume", "dataset": "daily_pv",
         "source": "三市场种子（演示）", "simulated": False},
    ]
    (d / "rounds.json").write_text(json.dumps([{"loop": 1, "factors": factors}], ensure_ascii=False, indent=1),
                                   encoding="utf-8")
    report = f"""# 三市场演示研究报告 · {RESEARCH_ID} v{VERSION} · {MARKET_ZH[m]}

假设：20 日动量与 5 日反转的等权合成在香港 / 英国 / 法国均有弱预测力（演示用，三市场同一组冻结因子）。
证伪：参照期（{REF_START} ~ {REF_END}）rank IC 显著为负或覆盖率不足。

- 市场：{MARKET_ZH[m]}（真实标准化行情，完整数据来自可信度检查的 daily_pv.h5）
- 因子：mom20、reversal5（price_volume，冻结代码见 factors.json）
- 组合：月度调仓、最新截面前 20% 等权、只做多
- 用途：验证同一研究版本的三市场信号接入模拟盘（港股长桥 / 非港股影子撮合共存）

本报告为端到端验证材料，不构成投资建议。
"""
    (d / "report.md").write_text(report, encoding="utf-8")
    print(f"[seed] 运行产物（{m}）：{d}")


# ---------------------------------------------------------------- 2. 提交材料 + 真实审批流

def packs_list() -> list[dict]:
    return [{"pack": p["pack"], "version": p["version"], "status": p["status"],
             "owner": p["owner"], "file": p["file"]} for p in rules.select(MARKETS)]


def build_m() -> dict:
    quality = {}
    for m in MARKETS:
        p = RUNTIME / "data" / "standardized" / f"{m}.parquet"
        quality[m] = {"sha256": hashlib.sha256(p.read_bytes()).hexdigest()} if p.exists() else {}
    return {
        "spec": {
            "id": RESEARCH_ID, "version": VERSION, "markets": MARKETS,
            "title_zh": TITLE, "hypothesis": "20 日动量与 5 日反转的等权合成在 HK/UK/FR 三市场均有弱预测力（演示）",
            "hypothesis_original": None,
            "rationale": "验证三市场通用信号的模拟盘接入：港股长桥通道与英法影子撮合在同一进程内共存",
            "falsification": "参照期 rank IC 在多数市场显著为负或截面覆盖不足",
            "mandate": "demo_crossborder_hk", "horizon": 20, "locked_at": now(),
        },
        "study": {"markets": {m: {
            "focus": {"loop": 1, "metrics": {"rank_ic": 0.02}, "significance": {"t": 1.5},
                      "credibility": {"label": "credible（三市场演示）", "state": "credible"}},
            "run_id": run_id(m), "kind": "rdagent", "price_source": {"simulated": False}, "insufficient": False,
        } for m in MARKETS}},
        "rules": {
            "setup": {"packs": packs_list(), "hits": [], "counts": {"block": 0, "warn": 0, "info": 0}, "blocked": False},
            "portfolio": {"packs": packs_list(), "hits": [], "counts": {"block": 0, "warn": 0, "info": 0}, "blocked": False},
        },
        "portfolio": {
            "terms": {"top": 0.2, "rebalance": "monthly", "long_only": True},
            "built_at": now(), "base_currency": "HKD",
            "period": {"start": REF_START, "end": REF_END},
            "metrics": {"excess_ann": 0.03, "sharpe": 0.6, "max_drawdown": -0.09},
            "attribution": {"mom20": 0.6, "reversal5": 0.4},
            "fx_split": {"local": 0.95, "fx": 0.05},
            "feedback": "三市场演示组合",
        },
        "report": {"path": RUNTIME / "results" / "runs" / run_id("hk") / "report.md", "name": "report.md"},
        "quality": {"markets": quality},
    }


def already_active() -> bool:
    try:
        return all(signals.entry(f"{RESEARCH_ID}.v{VERSION}.{m}")["state"] == "active" for m in MARKETS)
    except signals.CatalogError:
        return False


def seed_approval() -> str:
    m = build_m()
    bad = approval.preconditions(m)
    if bad:
        raise SystemExit(f"提交前置条件不满足：{bad}")
    sub = approval.submit(m, by=BY, note="三市场信号验证：演示材料 + 真实审批链")
    sid = sub["id"]
    print(f"[seed] 提交：{sid}（{len(sub['steps'])} 步审批）")
    guard = 0
    while sub["status"] == "in_review" and guard < 24:
        guard += 1
        role = sub["steps"][sub["current"]]["role"]
        if role == "运营 / 技术负责人":
            sub = approval.act(sid, role, by=BY, action="complete", note="三市场种子：完成部署核对",
                               markets=MARKETS,
                               thresholds={"rolling_rank_ic_60d_min": -0.05, "drawdown_vs_bench_max": -0.15},
                               current_fingerprint=approval.current_fingerprint(sid, m))
            print(f"[seed] 完成部署核对：{sub['status']}，获批市场 {sub['approved_markets']}")
        else:
            sub = approval.act(sid, role, by=BY, action="approve", note="三市场种子：批准")
            print(f"[seed] 批准：{role}")
    if sub["status"] not in ("approved", "approved_restricted"):
        raise SystemExit(f"审批未完成：{sub['status']}")
    print(f"[seed] 哈希链校验：{approval.verify_chain(sid)}")
    return sid


# ---------------------------------------------------------------- 入口

def main() -> None:
    for m in MARKETS:
        seed_run(m)
    if already_active():
        print(f"[seed] {RESEARCH_ID}.v{VERSION} 三市场信号已是 active，跳过审批")
    else:
        seed_approval()
    for m in MARKETS:
        sid = f"{RESEARCH_ID}.v{VERSION}.{m}"
        e = signals.entry(sid)
        print(f"[seed] 信号目录：{sid} state={e['state']}（{e['state_zh']}） production={e['production']} "
              f"simulated={e['simulated']} applicability={e['labels'].get('applicability')}")
        assert e["state"] == "active" and e["production"], f"{sid} 未进入生产状态"
    print("[seed] 完成：可执行 engine.enroll / POST /api/signals/<sid>/paper")


if __name__ == "__main__":
    main()
