"""Factopia 后端接口。

运行（独立服务，见 docker/api/Dockerfile 与 docker-compose.yml 的 api 服务）：
    uvicorn factopia.api.main:app --host 0.0.0.0 --port 8000

数据来自 /workspace/runtime/results，由 factopia.export 导出；研究规格示例、模拟授权与市场介绍来自 /workspace/configs。
研究规格的起草、版本与运行任务（Spec 第 16 章）：起草调用大模型；锁定的版本写入 /workspace/runtime/research；
发起运行只新建任务文件（/workspace/runtime/jobs），由后台运行器（runner 服务）执行。
"""
import json
import math
import os
import re
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

import pandas as pd
import yaml
from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from factopia import access
from factopia.agents import approve as agent_approve
from factopia.agents import policy as agent_policy
from factopia.agents import store as agent_store
from factopia.lang import joinlist, market_label, t
from factopia import sources as srcs
from factopia.research import draft as drafting
from factopia.research import evidence, mandates, regions, store, verdict
from factopia.research import seeds as seedlib
from factopia import rules as rulebook
from factopia.research.context import build_context
from factopia.rules import context as rule_ctx
from factopia.research.periods import HORIZONS, split_dates
from factopia.validate import metrics as vmetrics

RESULTS = Path(os.environ.get("FACTOPIA_RESULTS_DIR", "/workspace/runtime/results"))
CONFIGS = Path(os.environ.get("FACTOPIA_CONFIGS_DIR", "/workspace/configs"))
RUN_ID = re.compile(r"^[a-z]{2}_h\d{1,2}_\d{14}$")
ROUND_KEY = re.compile(r"^(baseline|\d{1,3})$")
MARKETS = ("hk", "uk", "fr")
MARKET_ZH = {"hk": "香港", "uk": "英国", "fr": "法国"}

app = FastAPI(title="Factopia API", version="0.1.0", docs_url="/api/docs", openapi_url="/api/openapi.json")


@app.middleware("http")
async def _region_view(request, call_next):
    """地区视角（第 14.20 节，展示用）：请求头 X-Factopia-Region 决定当前地区角色。"""
    token = access.set_role(request.headers.get(access.HEADER) or request.cookies.get(access.COOKIE) or request.query_params.get("region"))
    try:
        return await call_next(request)
    finally:
        access.reset(token)


@app.exception_handler(access.Denied)
def _region_denied(request, exc):
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=403, content={"detail": str(exc)})


@app.get("/api/access")
def access_info():
    """当前地区角色、可选角色与策略（本地视角，不是登录鉴权）。"""
    return access.info()


@app.exception_handler(PermissionError)
def _storage_not_ready(request, exc: PermissionError):
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=503, content={"detail": t("研究存储目录尚未初始化：请先启动后台运行器（runner 服务）")})


def _json(path: Path):
    if not path.exists():
        raise HTTPException(404, t("结果文件不存在：{name}（先运行生成该结果的命令：factopia.export / factopia.refdata）", name=path.name))
    return _cached_json(path, path.stat().st_mtime)


@lru_cache(maxsize=64)
def _cached_json(path: Path, mtime: float):  # 文件更新后 mtime 变化，缓存自动失效
    return _json_safe(json.loads(path.read_text(encoding="utf-8")))


def _json_safe(obj):
    """递归把 NaN/Inf 换成 None：历史 run.json/rounds.json 里的 NaN 字面量会让响应序列化 500。"""
    if isinstance(obj, dict):
        return {k: _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_json_safe(v) for v in obj]
    if isinstance(obj, float) and not math.isfinite(obj):
        return None
    return obj


def _run_dir(run_id: str) -> Path:
    if not RUN_ID.match(run_id) or not (RESULTS / "runs" / run_id / "run.json").exists():
        raise HTTPException(404, t("运行不存在：{run_id}", run_id=run_id))
    access.require(run_id.split("_", 1)[0], t("运行 {run_id}", run_id=run_id))       # 地区视角：运行编号以市场开头
    return RESULTS / "runs" / run_id


def _columns(df: pd.DataFrame) -> dict:
    """按列返回，日期转为字符串，缺失值为 null。"""
    out = {}
    for c in df.columns:
        s = df[c]
        if pd.api.types.is_datetime64_any_dtype(s):
            out[c] = s.dt.strftime("%Y-%m-%d").tolist()
        else:
            out[c] = [None if pd.isna(v) else round(float(v), 6) for v in s]
    return out


@app.get("/api/health")
def health():
    return {"status": "ok", "results": RESULTS.exists()}


# ---------------------------------------------------------------- 设置菜单：模型选择

@app.get("/api/settings/models")
def settings_models():
    """当前模型选择、可选项与费用（美元 / 百万 token）。环境变量映射只在配置里，不在界面出现。"""
    from factopia import settings as runtime_settings
    return runtime_settings.state()


class ModelSettingsIn(BaseModel):
    models: dict[str, str]


@app.put("/api/settings/models")
def settings_models_update(body: ModelSettingsIn):
    """保存模型选择；平台调用立即生效，RD-Agent 新任务在下一次启动时生效。"""
    from factopia import settings as runtime_settings
    try:
        return runtime_settings.save_models(body.models)
    except runtime_settings.SettingsError as e:
        raise HTTPException(422, str(e))


@app.get("/api/overview")
def overview():
    return _json(RESULTS / "overview.json")


@app.get("/api/alpha158/{horizon}/cube")
def cube(horizon: int):
    data = _json(RESULTS / "alpha158" / f"h{horizon}" / "cube.json")
    if access.cross_region():
        return data
    ms = set(access.markets())                                     # 地区视角：只保留本地区市场的统计
    keep = lambda d: {m: v for m, v in d.items() if m in ms} if isinstance(d, dict) else d
    return {**data, "factors": [{**f, "periods": {k: {**v, "t": keep(v.get("t")), "ric": keep(v.get("ric"))} for k, v in f["periods"].items()}}
                                for f in data["factors"]]}


@app.get("/api/alpha158/{horizon}/surface")
def surface(horizon: int, market: str | None = Query(None, pattern="^(hk|uk|fr)$")):
    data = _json(RESULTS / "alpha158" / f"h{horizon}" / "surface.json")
    if market:
        access.require(market, t("{market} 市场的因子评估", market=market_label(market)))
        return {**data, "markets": {market: data["markets"][market]}}
    return {**data, "markets": {m: v for m, v in data["markets"].items() if access.can(m)}}


def _idea_title_map() -> dict[str, str]:
    """研究编号 → 来源线索标题（线索的 links.research 记录已转立项的研究版本）。"""
    from factopia import ideas
    out: dict[str, str] = {}
    try:
        for idea in ideas.all_ideas():
            title = str(idea.get("title") or "").strip()
            for ref in (idea.get("links") or {}).get("research") or []:
                rid = str(ref).split(".v", 1)[0]
                if rid and title:
                    out.setdefault(rid, title)
    except Exception:
        pass
    return out


@app.get("/api/runs")
def runs():
    items = []
    idea_titles = _idea_title_map()
    for p in (RESULTS / "runs").glob("*/run.json"):
        run = _json(p)
        if access.can(run["market"]):                              # 地区视角
            item = {k: v for k, v in run.items() if k not in ("context", "log_dir")}
            try:
                spec = _run_spec(run)
            except Exception:
                spec = None
            rid = (run.get("research") or {}).get("id")
            item["research_title_zh"] = (spec or {}).get("title_zh")
            item["hypothesis_zh"] = (spec or {}).get("hypothesis_zh")
            item["idea_title"] = idea_titles.get(rid) if rid else None
            items.append(item)
    # 按真实开始时间倒序；不能按目录名排序：香港/英国/法国的 run_id 前缀不同，
    # 字典序会把旧 run 排到最前，导致「04 运行中」默认显示旧批次。
    items.sort(key=lambda r: str(r.get("started_at") or r.get("created_at") or r.get("run_id") or ""), reverse=True)
    return items


@app.get("/api/runs/{run_id}")
def run_detail(run_id: str):
    d = _run_dir(run_id)
    run = _json(d / "run.json")
    job = _job_of_run(run_id)
    batch = [_job_public(j) for j in store.list_jobs() if job and j["batch_id"] == job["batch_id"]]
    rounds = _json(d / "rounds.json")
    spec = _run_spec(run)
    rule = verdict.rules(spec) if spec else None
    return {"run": {**run, "state": _run_state(run, job)}, "rounds": rounds,
            "job": _job_public(job) if job else None, "batch": batch, "agent": _agent_of_run(run_id),
            "verdicts": verdict.judge_rounds(run, rounds, rule) if rule else None,
            "rule": ({k: rule[k] for k in ("primary", "ric_sign", "sign_from_text")} | {"primary_market": run["market"] == rule["primary"]}) if rule else None}


def _run_spec(run: dict) -> dict | None:
    """运行所用的锁定版本（页面发起的运行才有）。"""
    r = run.get("research") or {}
    rid, v = r.get("id"), r.get("version")
    if not rid or v is None or not drafting.ID_PATTERN.match(rid) or v not in store.versions(rid):
        return None
    return store.load_version(rid, v)


@app.get("/api/runs/{run_id}/backtest")
def backtest(run_id: str):
    d = _run_dir(run_id) / "backtest"
    return {p.stem: _columns(pd.read_parquet(p)) for p in sorted(d.glob("*.parquet"))}


@app.get("/api/runs/{run_id}/signal")
def signal(run_id: str):
    d = _run_dir(run_id) / "signal"
    return {p.stem: _columns(pd.read_parquet(p)) for p in sorted(d.glob("*.parquet"))}


def _compound(s: pd.Series) -> float:
    return float((1 + s).prod() - 1)


@app.get("/api/runs/{run_id}/monthly")
def monthly(run_id: str):
    """各轮的月度与年度收益（扣成本后超额收益、基准指数，按日复利，与净值图一致）。"""
    out = {}
    for p in sorted((_run_dir(run_id) / "backtest").glob("*.parquet")):
        df = pd.read_parquet(p, columns=["date", "excess_with_cost", "bench"])
        idx = pd.to_datetime(df["date"])
        rows = []
        for keys, g in df.groupby([idx.dt.year, idx.dt.month]):
            rows.append({"year": int(keys[0]), "month": int(keys[1]), "days": len(g),
                         "excess": round(_compound(g["excess_with_cost"]), 6), "bench": round(_compound(g["bench"]), 6)})
        years = [{"year": int(y), "days": len(g), "excess": round(_compound(g["excess_with_cost"]), 6),
                  "bench": round(_compound(g["bench"]), 6)} for y, g in df.groupby(idx.dt.year)]
        out[p.stem] = {"months": rows, "years": years}
    return out


@app.get("/api/runs/{run_id}/quantiles")
def quantiles(run_id: str):
    """各轮的分组收益（按模型打分分 5 组）。"""
    d = _run_dir(run_id) / "quantile"
    return {p.stem: _json(p) for p in sorted(d.glob("*.json"))}


@app.get("/api/runs/{run_id}/positions/{key}")
def positions(run_id: str, key: str, step: int = Query(5, ge=1, le=60)):
    """持仓矩阵：每隔 step 个交易日取一次，股票按持有天数排序。"""
    if not ROUND_KEY.match(key):
        raise HTTPException(404, t("轮次不存在"))
    path = _run_dir(run_id) / "positions" / f"{key}.parquet"
    if not path.exists():
        raise HTTPException(404, t("该轮没有持仓记录"))
    df = pd.read_parquet(path)
    dates = sorted(df["date"].unique())[::step]
    df = df[df["date"].isin(dates)]
    order = df.groupby("instrument").size().sort_values(ascending=False).index.tolist()
    pivot = df.pivot(index="date", columns="instrument", values="weight").reindex(columns=order).fillna(0.0)
    return {
        "dates": [pd.Timestamp(d).strftime("%Y-%m-%d") for d in pivot.index],
        "instruments": order,
        "weights": [[round(float(v), 5) for v in row] for row in pivot.to_numpy()],
    }


@app.get("/api/runs/{run_id}/events")
def run_events(run_id: str):
    """过程事件（供运行中页面显示或回放）。完整提示词较长，按需从 /prompt 接口读取。"""
    events = _json(_run_dir(run_id) / "events.json")
    return [{**{k: v for k, v in e.items() if k not in ("system", "user")}, "index": i, "has_prompt": bool(e.get("user"))}
            for i, e in enumerate(events)]


@app.get("/api/runs/{run_id}/events/{index}/prompt")
def run_event_prompt(run_id: str, index: int):
    events = _json(_run_dir(run_id) / "events.json")
    if not 0 <= index < len(events) or not events[index].get("user"):
        raise HTTPException(404, t("该事件没有保存提示词"))
    e = events[index]
    return {"system": e["system"], "user": e["user"], "response": e.get("response")}


RUNNING_WINDOW = timedelta(minutes=30)  # 没有任务记录的运行（命令行启动）：最后一次记录后 30 分钟内视为"运行中"
JOB_STATE = {"queued": "排队中", "running": "运行中", "done": "已完成", "failed": "失败", "cancelled": "已停止",
             "budget_stopped": "超出预算停止"}


def _job_of_run(run_id: str) -> dict | None:
    return next((j for j in store.list_jobs() if j.get("run_id") == run_id), None)


def _agent_of_run(run_id: str) -> dict | None:
    """该运行是否由研究迭代 Agent 的子任务触发。"""
    for agent in agent_store.list_agents():
        for jid in agent.get("child_jobs") or []:
            try:
                child = store.load_job(jid)
            except (FileNotFoundError, OSError):
                continue
            if child.get("run_id") == run_id:
                return {"agent_id": agent["agent_id"], "state": agent.get("state"),
                        "current_version": agent.get("current_version"),
                        "research_id": (agent.get("root") or {}).get("research_id")}
    return None


def _job_public(job: dict) -> dict:
    return {k: v for k, v in job.items() if k != "log_dir"} | {"state_zh": JOB_STATE.get(job["state"], job["state"])}


def _run_state(run: dict, job: dict | None = None) -> str:
    if job:
        return {"running": "运行中", "done": "已完成"}.get(job["state"], "已中止")
    if run.get("status") == "done":
        return "已完成"
    ended = run.get("ended_at")
    if ended and datetime.now(timezone.utc) - datetime.fromisoformat(ended) < RUNNING_WINDOW:
        return "运行中"
    return "已中止"


def _run_summary(run: dict, how: str, jobs_by_run: dict) -> dict:
    job = jobs_by_run.get(run["run_id"])
    return {
        "run_id": run["run_id"], "market": run["market"], "rounds": run.get("rounds"), "adopted": run.get("adopted"),
        "cost_usd": run.get("cost_usd"), "started_at": run.get("started_at"), "state": _run_state(run, job),
        "context_leak": run.get("context_leak"), "linked": how,
        "version": ((run.get("research") or {}).get("version")),
        "job_id": job["job_id"] if job else None, "job_state": job["state"] if job else None,
        "job_error": job.get("error") if job else None,
        "baseline_return": (((run.get("baseline") or {}).get("metrics")) or {}).get("annual_return_with_cost"),
        "best_return": _best_return(run["run_id"]),
    }


@app.get("/api/projects")
def projects():
    """研究项目：页面上锁定的研究规格（runtime/research，取最新版本）与示例（configs/research），及其运行与任务。

    运行日志中记录了研究规格编号的直接关联；更早的运行按市场与预测周期关联到示例（linked = "推断"）。
    """
    specs = []
    for rid in store.research_ids():
        vs = store.versions(rid)
        specs.append({**store.load_version(rid, vs[-1]), "versions": vs, "example": False})
    known = {s["id"] for s in specs}
    for p in sorted((CONFIGS / "research").glob("*.yaml")):
        ex = yaml.safe_load(p.read_text(encoding="utf-8"))
        if ex["id"] not in known:
            specs.append({**ex, "markets": [ex["market"]], "versions": [], "example": True})
    all_runs = [r for r in (_json(p) for p in sorted((RESULTS / "runs").glob("*/run.json"), reverse=True)) if access.can(r["market"])]
    all_jobs = [j for j in store.list_jobs() if access.can(j["market"])]            # 地区视角
    specs = [sp for sp in specs if any(access.can(m) for m in (sp.get("markets") or [sp.get("market")]))]
    jobs_by_run = {j["run_id"]: j for j in all_jobs if j.get("run_id")}
    items = []
    for spec in specs:
        linked = []
        for run in all_runs:
            rid = (run.get("research") or {}).get("id")
            if rid == spec["id"]:
                linked.append(_run_summary(run, "记录", jobs_by_run))
            elif spec["example"] and rid is None and run["market"] == spec["market"] and run.get("horizon", 20) == spec.get("horizon", 20):
                linked.append(_run_summary(run, "推断", jobs_by_run))
        exported = {r["run_id"] for r in linked}
        pending = [_job_public(j) for j in reversed(all_jobs)
                   if j["research_id"] == spec["id"] and j.get("kind") not in ("validate", "monitor", "paper") and j.get("run_id") not in exported
                   and j["state"] in ("queued", "running", "failed")]
        states = [r["state"] for r in linked] + [j["state_zh"] for j in pending]
        status = ("运行中" if "运行中" in states else "排队中" if "排队中" in states else "已完成" if "已完成" in states
                  else "已中止" if states else "已锁定" if spec["versions"] else "示例")
        items.append({"id": spec["id"], "title": spec.get("title_zh") or spec.get("direction", ""),
                      "markets": spec.get("markets") or [spec.get("market")], "horizon": spec.get("horizon", 20),
                      "hypothesis": spec.get("hypothesis_zh") or spec.get("hypothesis", ""),
                      "versions": spec["versions"], "example": spec["example"], "status": status,
                      "runs": linked, "jobs": pending})
    return items


@app.get("/api/projects/search")
def project_search(q: str = Query(..., min_length=1, max_length=300)):
    """研究项目语义检索：AI 搜索用向量模型比较查询与项目标题 + 假设；向量不可用时退回关键词。"""
    from factopia.research import semantic
    return semantic.search_projects(q, projects())


def _best_return(run_id: str) -> float | None:
    rounds = _json(RESULTS / "runs" / run_id / "rounds.json")
    adopted = [r["metrics"]["annual_return_with_cost"] for r in rounds if r.get("decision") and r.get("metrics")]
    return adopted[-1] if adopted else None


# ── 研究规格：起草、预览、锁定、运行（Spec 第 16 章）──────────────────────────────

class ExternalEvidence(BaseModel):
    title: str = Field(max_length=300)
    url: str = Field(max_length=1000)
    published: str | None = Field(None, max_length=20)
    snippet: str = Field("", max_length=3000)
    source: str | None = Field(None, max_length=200)


class DraftIn(BaseModel):
    hypothesis: str = Field(min_length=10, max_length=4000)
    direction: str = Field("", max_length=1000)
    markets: list[str] = Field(min_length=1)
    horizon: int = 20
    mandate: str
    groups: list[str] = []
    include_past_runs: bool = True
    idea_id: str | None = None          # 来自研究线索池（第 17 章）
    idea_ids: list[str] = Field([], max_length=24)   # 合并转立项 / 追加线索：全部来源线索（第 17.12 节）
    combo_id: str | None = None
    based_on: str | None = Field(None, max_length=60)   # 追加线索：已有研究 <id>.v<版本>
    seeds: dict | None = None           # 起点因子：因子库中已有因子做变体 / 组合（第 16.7 节扩展）
    external_evidence: list[ExternalEvidence] = Field([], max_length=8)   # 研究立项页可选联网检索结果


def _check_markets(markets: list[str]) -> None:
    if not markets or any(m not in MARKETS for m in markets):
        raise HTTPException(422, t("市场必须是 {markets} 中的一个或多个", markets=joinlist(MARKETS)))


@app.get("/api/mandates")
def list_mandates():
    """模拟客户授权（configs/mandates），已解析为条款、挖掘约束与需要 AI 解释的自由文本条款。"""
    return [mandates.parse(m) for m in mandates.load_all()]


@app.get("/api/research/regions")
def region_differences(markets: str = Query(..., pattern="^(hk|uk|fr)(,(hk|uk|fr))*$"), mandate: str | None = None):
    """地区差异清单（BR-34）：交易机制、成本、币种与基准、披露与会计、地区规则。"""
    ms = list(dict.fromkeys(markets.split(",")))
    return regions.differences(ms, rule_ctx.mandate(mandate) if mandate else None)


@app.get("/api/library")
def factor_library(source: str | None = Query(None, pattern="^(alpha158|approved|proprietary)$")):
    """内部因子库（BR-35）：Alpha158 公开基准、获批信号、团队专有因子（接口）。"""
    from factopia.research import library
    return {"summary": library.summary(), "items": library.items([source] if source else None)}


@app.get("/api/knowledge/search")
def knowledge_search(q: str = Query(..., min_length=1, max_length=300), kinds: str | None = None, llm: bool = True):
    """语义检索（BR-25）：因子库、内部研究、字段口径、经批准的外部公告；大模型多语言改写 + BM25。"""
    from factopia.research import semantic
    ks = [k for k in (kinds or "").split(",") if k in semantic.KIND_ZH] or None
    return semantic.search(q, ks, use_llm=llm)


@app.get("/api/research/seeds")
def seed_candidates(markets: str = Query("hk,uk,fr"), source: str | None = Query(None, pattern="^(alpha158|approved|proprietary)$")):
    """起点因子候选（因子库中可作为研究起点的条目）。统计只用测试期之前的数据。"""
    ms = [m for m in markets.split(",") if m in MARKETS]
    return seedlib.candidates(ms or list(MARKETS), source)


class SeedsIn(BaseModel):
    seeds: list[str] = Field([], max_length=6)
    mode: str = "open"
    brief: str = Field("", max_length=2000)
    markets: list[str] = Field(min_length=1)
    horizon: int = 20
    n: int = Field(4, ge=1, le=6)


@app.post("/api/research/seeds/propose")
def seeds_propose(body: SeedsIn):
    """AI 审查因子库并提出变体 / 组合研究构想（约 10–40 秒）。"""
    _check_markets(body.markets)
    try:
        return seedlib.propose(body.seeds, body.mode, body.brief, body.markets, body.horizon, body.n)
    except seedlib.SeedError as e:
        raise HTTPException(422, str(e))
    except drafting.DraftError as e:
        raise HTTPException(502, str(e))


@app.get("/api/web/search")
def web_search(q: str = Query(..., min_length=1, max_length=300), before: str | None = None,
               count: int = Query(8, ge=1, le=20)):
    """联网搜索（可选）：只返回测试期之前、日期可靠的外部资料。"""
    from factopia.research import websearch
    return websearch.search(q, before=before, count=count)


@app.post("/api/research/draft")
def research_draft(body: DraftIn):
    """AI 起草研究规格（RS-02）：约 30–60 秒。"""
    _check_markets(body.markets)
    if body.horizon not in HORIZONS:
        raise HTTPException(422, t("预测周期必须是 {horizons} 之一", horizons=joinlist(HORIZONS)))
    if body.based_on:
        parent_id = body.based_on.split(".", 1)[0]
        term = store.termination(parent_id)
        if term:
            raise HTTPException(409, t("研究已人工终止（{by}，{at}）：不能再生成新版本",
                                       by=term.get("by") or "—", at=term.get("at") or "—"))
    try:
        return drafting.make_draft(body.model_dump())
    except KeyError:
        raise HTTPException(404, t("授权不存在：{mandate}", mandate=body.mandate))
    except seedlib.SeedError as e:
        raise HTTPException(422, str(e))
    except drafting.DraftError as e:
        raise HTTPException(502, str(e))


class PreviewIn(BaseModel):
    spec: dict
    market: str


@app.post("/api/research/preview")
def research_preview(body: PreviewIn):
    """提示词预览（RS-07）：调用 Factopia-Agent 场景子类运行时使用的同一个函数。"""
    _check_markets([body.market])
    spec = _prepare_spec(body.spec, lock=False)
    dates = split_dates(body.market, spec["horizon"])
    text = build_context(body.market, spec["horizon"], spec, dates["TEST_START"])
    return {"market": body.market, "test_start": dates["TEST_START"], "dates": dates, "text": text, "chars": len(text)}


EDITABLE = ("hypothesis", "rationale", "directions", "exclusions", "falsification")
LOCKED_BY = "研究员（未登录）"


TEST_YEAR = re.compile(r"20(2[2-9]|[3-9]\d)\s*年?")


def test_period_mentions(spec: dict) -> list[str]:
    text = " ".join(str(x) for x in (spec.get("hypothesis"), spec.get("directions"), spec.get("exclusions"),
                                     spec.get("hypothesis_original"), spec.get("direction_original")))
    return sorted({m.group(0).strip() for m in TEST_YEAR.finditer(text)})


def _prepare_spec(raw: dict, lock: bool) -> dict:
    """整理研究规格：校验必填字段；以往运行只取假设方向与是否采纳（第 16.6 节）。"""
    spec = {k: raw.get(k) for k in (
        "id", "title_zh", "based_on", "mandate", "markets", "horizon", "hypothesis_original", "direction_original",
        "hypothesis", "hypothesis_zh", "rationale", "directions", "exclusions", "falsification", "data_needs",
        "constraints", "evidence", "questions", "run", "ai_draft", "signal_source", "seeds")}
    spec["horizon"] = int(spec.get("horizon") or 20)
    if spec.get("seeds"):
        try:
            spec["seeds"] = seedlib.normalize(spec["seeds"])      # 编号以因子库为准重新校验，统计不入规格
        except seedlib.SeedError as e:
            raise HTTPException(422, str(e))
    spec["signal_source"] = spec.get("signal_source") or "price_volume"     # price_volume：Factopia-Agent；text：文本信号研究（第 14.17 节）
    if spec["signal_source"] not in ("price_volume", "text"):
        raise HTTPException(422, t("信号来源须为 price_volume（量价，Factopia-Agent）或 text（文本信号）"))
    spec["markets"] = spec.get("markets") or []
    _check_markets(spec["markets"])
    ev = spec.get("evidence") or {}
    spec["past_runs"] = (evidence.past_runs_lines(evidence.past_runs(spec["markets"], spec["horizon"]))
                         if ev.get("include_past_runs") else [])
    if not lock:
        return spec
    problems = []
    if not drafting.ID_PATTERN.match(str(spec.get("id") or "")):
        problems.append("编号须为 3–40 个小写字母、数字或下划线，以字母开头")
    for k, name in (("hypothesis", "规范化假设"), ("falsification", "可证伪测试")):
        if not str(spec.get(k) or "").strip():
            problems.append(f"{name}为必填")
    if not str((spec.get("rationale") or {}).get("note") or "").strip():
        problems.append("经济逻辑为必填")
    if any(not q.get("confirmed") for q in spec.get("questions") or []):
        problems.append("还有待确认事项未处理")
    if spec["signal_source"] == "text" and not verdict.rules(spec)["sign_from_text"]:
        problems.append("文本信号研究须在可证伪测试中写明 rank IC 的方向（positive / negative）：回测按该方向选股")
    # MINE-11：与页面相同的防泄漏检查在后端再做一次（直接调用接口也不能绕过）；可证伪测试按规定写明测试期，不算
    mentions = test_period_mentions(spec)
    if mentions and not any(q.get("confirmed") and "测试期年份" in str(q.get("text")) for q in spec.get("questions") or []):
        problems.append(f"规格中出现测试期年份（{'、'.join(mentions)}）：须确认已知悉泄漏风险")
    if problems:
        raise HTTPException(422, "；".join(problems))
    # 地区差异清单（BR-34）：锁定时按市场、授权与数据需求重新生成并随版本保存
    spec["region_diff"] = regions.differences(spec["markets"], rule_ctx.mandate(spec.get("mandate")), spec.get("data_needs"))
    original = (spec.get("ai_draft") or {}).get("original") or {}
    at = store.now()
    spec["edits"] = [{"field": k, "by": LOCKED_BY, "at": at} for k in EDITABLE if k in original and original[k] != spec.get(k)]
    spec["locked_by"] = LOCKED_BY
    return spec


@app.post("/api/research/versions")
def lock_version(body: dict):
    """锁定研究规格（RS-08）：生成新的版本号，此后不可修改。锁定前先做立项预检（BR-21）：命中阻断规则不允许锁定。"""
    spec = _prepare_spec(body, lock=True)
    term = store.termination(spec.get("id"))
    if term:
        raise HTTPException(409, t("研究已人工终止（{by}，{at}）：不能再生成新版本",
                                   by=term.get("by") or "—", at=term.get("at") or "—"))
    pre = rulebook.evaluate(rule_ctx.setup_context(spec), ["setup"])
    if pre["blocked"]:
        hits = [f"{h['rule_id']} {h['title']}（{h['reason']}）" for h in pre["hits"] if h["severity"] == "block"]
        raise HTTPException(422, t("立项预检命中阻断规则，不能锁定：{hits}", hits="；".join(hits)))
    spec["precheck_setup"] = pre
    saved = store.save_version(spec)
    ad = spec.get("ai_draft") or {}
    for iid in dict.fromkeys([*([ad["idea_id"]] if ad.get("idea_id") else []), *(ad.get("idea_ids") or [])]):   # 研究线索转立项（第 17.6、17.12 节）
        from factopia import ideas
        ideas.mark_converted(iid, saved["id"], saved["version"], LOCKED_BY, ad.get("combo_id"))
    return saved


# ---------------------------------------------------------------- 研究线索池（第 17 章，EXT-01）

def _ideas():
    from factopia import ideas
    return ideas


def _idea_call(fn, *a, **k):
    I = _ideas()
    try:
        return fn(*a, **k)
    except I.IdeaError as e:
        raise HTTPException(404 if "不存在" in str(e) else 422, str(e))


def _idea_check(iid: str) -> None:
    _idea_call(_ideas().detail, iid)                   # 不存在 → 404；地区不可见 → 403（留痕）


@app.get("/api/ideas")
def ideas_list(channel: str | None = None, status: str | None = None, market: str | None = Query(None, pattern="^(hk|uk|fr)$")):
    """研究线索池：先同步自动回流（监控预警、组合归因、审批退回），按地区视角过滤。"""
    return _ideas().listing(channel, status, market)


@app.get("/api/ideas/search")
def ideas_search(q: str = Query(..., min_length=1, max_length=300)):
    """线索池 AI 查询：用 embedding 匹配标题与概述；向量不可用时退回关键词。"""
    from factopia.research import semantic
    return semantic.search_ideas(q, _ideas().listing()["items"])


@app.get("/api/ideas/{iid}")
def ideas_detail(iid: str):
    return _idea_call(_ideas().detail, iid)


class IdeaIn(BaseModel):
    channel: str
    title: str = Field(max_length=200)
    body: str = Field("", max_length=20000)
    markets: list[str] = []
    submitted_by: str = Field(max_length=60)
    role: str | None = None
    confirm_no_client_data: bool = False
    direction: str | None = None
    period: str | None = None
    feedback_role: str | None = None
    document: dict | None = None
    ai_suggestion: dict | None = None
    source_ref: dict | None = None


class IdeaUpdateIn(BaseModel):
    title: str = Field(max_length=200)
    body: str = Field("", max_length=20000)
    markets: list[str] = []
    submitted_by: str = Field(max_length=60)
    confirm_no_client_data: bool = False
    direction: str | None = None
    period: str | None = None
    feedback_role: str | None = None
    document: dict | None = None


@app.post("/api/ideas")
def ideas_create(body: IdeaIn):
    """提交线索；论文渠道文件以 base64 传入（≤ 100 MB），提交后自动抽取候选因子（失败不影响提交）。"""
    for m in body.markets:
        access.require(m, t("在其他地区市场提交线索"))
    I = _ideas()
    idea = _idea_call(I.create, body.model_dump())
    if idea["channel"] == "paper":
        try:
            idea = I.extract(idea["id"], body.submitted_by)
        except (I.IdeaError, drafting.DraftError) as e:
            idea = {**idea, "extract_error": str(e)}
    return idea


@app.put("/api/ideas/{iid}")
def ideas_update(iid: str, body: IdeaUpdateIn):
    """修改人工线索的文本、市场与渠道字段；自动回流线索不可修改。"""
    _idea_check(iid)
    for m in body.markets:
        access.require(m, t("在其他地区市场提交线索"))
    return _idea_call(_ideas().update, iid, body.model_dump())


class IdeaSuggestIn(BaseModel):
    channel: str
    markets: list[str] = []
    avoid: list[str] = []
    seed: str = Field("", max_length=500)       # 研究员的想法种子（可选）
    skip_angle: str | None = None                # "换一个"时排除当前方向


@app.post("/api/ideas/suggest")
def ideas_suggest(body: IdeaSuggestIn):
    """AI 默认假设（第 17.11 节）：投资假设 / 研究员经验 / 人工反馈渠道；按平台证据选方向，或以研究员的想法种子为主线。约 10–30 秒。"""
    from factopia.ideas import suggest
    ms = [m for m in body.markets if access.can(m)] or access.markets()
    try:
        return suggest.suggest(body.channel, ms, body.avoid[:20], body.seed, body.skip_angle)
    except (_ideas().IdeaError, drafting.DraftError) as e:
        raise HTTPException(502 if isinstance(e, drafting.DraftError) else 422, str(e))


@app.post("/api/ideas/{iid}/ai-hypothesis")
def ideas_ai_hypothesis(iid: str):
    """自动回流线索：AI 改写为可检验的研究假设（只生成一次，存入线索并留痕）。"""
    _idea_check(iid)
    from factopia.ideas import suggest
    try:
        return suggest.auto_hypothesis(iid)
    except (_ideas().IdeaError, drafting.DraftError) as e:
        raise HTTPException(502 if isinstance(e, drafting.DraftError) else 422, str(e))


@app.post("/api/ideas/{iid}/extract")
def ideas_extract(iid: str, by: str = Query("研究员（未登录）", max_length=60)):
    _idea_check(iid)
    return _idea_call(_ideas().extract, iid, by)


class IdeaActIn(BaseModel):
    action: str
    by: str = Field(max_length=60)
    note: str = Field("", max_length=1000)
    target: str | None = None


@app.post("/api/ideas/{iid}/act")
def ideas_act(iid: str, body: IdeaActIn):
    _idea_check(iid)
    return _idea_call(_ideas().act, iid, body.action, body.by, body.note, body.target)


class IdeaCombineIn(BaseModel):
    ids: list[str] = Field(max_length=8)
    by: str = Field(max_length=60)
    base: str | None = Field(None, max_length=40)       # 追加到已有研究：研究编号


@app.post("/api/ideas/combine")
def ideas_combine(body: IdeaCombineIn):
    """合并转立项（第 17.12 节）：多条线索由 AI 合成一个研究假设，或追加到已有研究。约 10–30 秒。"""
    for iid in body.ids:
        _idea_check(iid)
    if body.base:
        sp = _json_spec(body.base)
        if not any(access.can(m) for m in sp.get("markets") or []):
            access.deny(t("研究 {rid}", rid=body.base), (sp.get("markets") or [None])[0])
    from factopia.ideas import combine
    try:
        return combine.combine(body.ids, body.by, body.base)
    except (_ideas().IdeaError, drafting.DraftError) as e:
        raise HTTPException(502 if isinstance(e, drafting.DraftError) else 422, str(e))


def _json_spec(rid: str) -> dict:
    vs = store.versions(rid) if drafting.ID_PATTERN.match(rid) else []
    if not vs:
        raise HTTPException(404, t("研究不存在或还没有锁定的版本：{rid}", rid=rid))
    return store.load_version(rid, vs[-1])


class IdeaConvertIn(BaseModel):
    factors: list[str] = []


@app.post("/api/ideas/{iid}/convert")
def ideas_convert(iid: str, body: IdeaConvertIn):
    """生成预填到研究立项页的假设文字；锁定研究版本时线索才标记为已转立项。"""
    _idea_check(iid)
    return _idea_call(_ideas().prefill, iid, body.factors or None)


@app.post("/api/ideas/{iid}/brief")
def ideas_brief_create(iid: str):
    """AI 调研（WF-03）：为线索启动有界调研循环，产出研究规格草稿（进入审核页）或「暂不可立项」结论。"""
    _idea_check(iid)
    from factopia.agents import brief, policy as policy_mod
    try:
        idea = _ideas().detail(iid)
        rec = brief.create(iid, idea, policy_mod.load_brief())
        job = store.create_brief_job(rec["brief_id"], iid, rec["idea"]["markets"],
                                     float(rec["policy"]["budget_usd"]))
        rec["job_id"] = job["job_id"]
        brief.save(rec)
    except brief.BriefError as e:
        raise HTTPException(409 if "已有" in str(e) else 422, str(e))
    except policy_mod.PolicyError as e:
        raise HTTPException(422, str(e))
    return {"brief_id": rec["brief_id"], "job_id": job["job_id"], "state": rec["state"],
            "created_at": rec["created_at"]}


@app.get("/api/ideas/{iid}/brief")
def ideas_brief_latest(iid: str):
    """最新一次 AI 调研的状态、轮次与结论（前端 5 秒轮询）。"""
    _idea_check(iid)
    from factopia.agents import brief
    rec = brief.latest(iid)
    if not rec:
        raise HTTPException(404, t("该线索还没有 AI 调研记录"))
    rounds = []
    for n in range(1, int(rec.get("round") or 0) + 1):
        rounds.append({"round": n,
                       "plan": brief.read_round(rec["brief_id"], n, "plan"),
                       "action": brief.read_round(rec["brief_id"], n, "action"),
                       "conclusion": brief.read_round(rec["brief_id"], n, "conclusion")})
    return {"brief": rec, "rounds": rounds}


# ---------------------------------------------------------------- 地区规则包与预检（第 14.12 节）

@app.get("/api/rules/packs")
def rule_packs():
    """规则包（通用 + 各市场）与数据来源登记表。"""
    try:
        packs = rulebook.load_packs()
    except rulebook.RuleError as e:
        raise HTTPException(500, t("规则包格式错误：{e}", e=e))
    return {"packs": list(packs.values()), "sources": rulebook.load_sources(), "disclaimer": rulebook.DISCLAIMER,
            "severity_zh": rulebook.SEVERITY_ZH, "stage_zh": rulebook.STAGE_ZH,
            "category_zh": rulebook.CATEGORY_ZH, "status_zh": rulebook.STATUS_ZH}


class PrecheckIn(BaseModel):
    spec: dict
    overrides: dict = {}


@app.post("/api/rules/precheck")
def rules_precheck(body: PrecheckIn):
    """立项预检（锁定前，草稿页调用）：授权、市场、数据来源与许可。overrides 用于演示违规场景。"""
    spec = body.spec
    _check_markets(spec.get("markets") or [])
    return rulebook.evaluate(rule_ctx.setup_context(spec, body.overrides), ["setup"])


class RulesCheckIn(BaseModel):
    overrides: dict = {}


def _version_rules(research_id: str, version: int, overrides: dict) -> dict:
    spec = get_version(research_id, version)
    setup = spec.get("precheck_setup") if not overrides else None
    setup = setup or rulebook.evaluate(rule_ctx.setup_context(spec, overrides), ["setup"])
    st = study(research_id, version)
    has_pf = any((e.get("focus") or {}) for e in st["markets"].values())
    pctx = rule_ctx.portfolio_context(spec, st, overrides) if has_pf else None
    pf = rulebook.evaluate(pctx, ["portfolio"]) if has_pf else None
    return {"research_id": research_id, "version": version, "setup": setup, "portfolio": pf,
            "portfolio_source": {m: v["source"] for m, v in (pctx or {}).get("portfolio", {}).items()},
            "portfolio_note": None if has_pf else "还没有完成的运行：组合生成后才能做组合预检",
            "focus": {m: {"run_id": e.get("run_id"), "loop": (e.get("focus") or {}).get("loop")} for m, e in st["markets"].items()},
            "overrides": overrides,
            # 规则命中的处理状态（审批台的确认 / 例外）；合成违规样例时不显示
            "handling": None if overrides else _approval_mod().handling(research_id, version)}


@app.get("/api/research/{research_id}/versions/{version}/rules")
def version_rules(research_id: str, version: int):
    """一个锁定版本的两次预检：立项预检（锁定时存档）与组合预检（采纳轮次的持仓与诊断）。"""
    return _rules_view(_version_rules(research_id, version, {}))


@app.post("/api/research/{research_id}/versions/{version}/rules")
def version_rules_check(research_id: str, version: int, body: RulesCheckIn):
    """带演示覆盖的预检：如把授权改为允许卖空、加入受限证券、追加卖空持仓，验证规则能否拦截（不写入任何文件）。"""
    return _rules_view(_version_rules(research_id, version, body.overrides))


def _rules_view(r: dict) -> dict:
    """地区视角：只保留通用规则与本地区市场的命中（命中证据可能含其他地区的持仓）。"""
    if access.cross_region():
        return r
    keep = lambda h: str(h.get("market")) == "all" or any(access.can(m) for m in str(h.get("market")).split(","))
    return {k: ({**v, "hits": [h for h in v["hits"] if keep(h)]} if isinstance(v, dict) and "hits" in v else v) for k, v in r.items()}


@app.get("/api/research/{research_id}/versions")
def list_versions(research_id: str):
    if not drafting.ID_PATTERN.match(research_id):
        raise HTTPException(404, t("研究项目不存在"))
    return [store.load_version(research_id, v) for v in store.versions(research_id)]


@app.get("/api/research/{research_id}/versions/{version}")
def get_version(research_id: str, version: int):
    if not drafting.ID_PATTERN.match(research_id) or version not in store.versions(research_id):
        raise HTTPException(404, t("版本不存在"))
    return store.load_version(research_id, version)


def _study_market(m: str, runs: list[dict], jobs: list[dict], rule: dict) -> dict:
    """一个市场的结论：取最近一次完成的运行（没有则取最近一次运行），按可证伪测试判定各轮。"""
    jobs_by_run = {j["run_id"]: j for j in jobs if j.get("run_id")}
    active = next((j for j in reversed(jobs) if j["market"] == m and j["state"] in ("queued", "running")), None)
    mine = [r for r in runs if r["market"] == m]
    done = [r for r in mine if (jobs_by_run.get(r["run_id"]) or {}).get("state", "done" if r.get("status") == "done" else "") == "done"]
    run = (done or mine or [None])[0]
    entry = {"market": m, "primary": m == rule["primary"], "job": _job_public(active) if active else None,
             "attempts": len(mine)}
    if run is None:
        return entry | {"state": active["state"] if active else "none", "run_id": None, "focus": None, "rounds": []}
    job = jobs_by_run.get(run["run_id"])
    state = job["state"] if job else ("done" if run.get("status") == "done" else "incomplete")
    rounds = _json(RESULTS / "runs" / run["run_id"] / "rounds.json")
    judged = {v["loop"]: v for v in verdict.judge_rounds(run, rounds, rule)}
    qdir = RESULTS / "runs" / run["run_id"] / "quantile"
    rows = []
    for r in rounds:
        mt = r.get("metrics") or {}
        sig = _signal_sig(run["run_id"], r["loop"], run["horizon"])
        rows.append({"loop": r["loop"], "decision": r.get("decision"), "rank_ic": mt.get("rank_ic"),
                     "rank_ic_t": sig.get("t") if sig else None,
                     "return": mt.get("annual_return_with_cost"), "drawdown": mt.get("max_drawdown_with_cost"),
                     "passed": judged[r["loop"]]["passed"], "hypothesis": r.get("hypothesis")})
    focus = verdict.focus_round(rounds)
    fo = None
    if focus:
        q = qdir / f"{focus['loop']}.json"
        qd = _json(q) if q.exists() else None
        fo = {"loop": focus["loop"], "metrics": focus["metrics"], "checks": judged[focus["loop"]]["checks"],
              "passed": judged[focus["loop"]]["passed"], "hypothesis": focus.get("hypothesis"),
              "factors": [f["name"] for f in focus.get("factors") or []],
              "quantile": {k: qd[k] for k in ("spread_mean", "spread_positive_share", "tie_share", "groups")} if qd else None}
        sig = _signal_sig(run["run_id"], focus["loop"], run["horizon"])
        val = _validation(run["run_id"], focus["loop"])
        vjob = _validate_job(run["run_id"], focus["loop"])
        diag = RESULTS / "runs" / run["run_id"] / "diagnostics" / f"{focus['loop']}.json"
        bdiag = RESULTS / "runs" / run["run_id"] / "diagnostics" / "baseline.json"
        fo |= {"diagnostics": _json(diag) if diag.exists() else None,
               "baseline_diagnostics": _json(bdiag) if bdiag.exists() else None}
        ties = _score_ties(run["run_id"], focus["loop"])
        fo |= {"significance": sig, "ties": ties, "credibility": verdict.credibility(val, sig, rule, ties),
               "validation": _validation_summary(val), "validation_job": _job_public(vjob) if vjob else None}
    entry |= {"kind": run.get("kind", "rdagent"), "insufficient": run.get("insufficient"), "price_source": run.get("price_source"),
              "text_dataset": run.get("text_dataset"), "score_direction": run.get("score_direction", 1)}
    return entry | {"state": state, "run_id": run["run_id"], "cost_usd": run["cost_usd"], "duration_s": run.get("duration_s"),
                    "baseline": (run.get("baseline") or {}).get("metrics"), "rounds": rows, "focus": fo}


def _signal_sig(run_id: str, loop, horizon: int) -> dict | None:
    """测试期逐日 rank IC 的显著性（导出的 signal 文件；Newey-West t 值）。"""
    p = RESULTS / "runs" / run_id / "signal" / f"{loop}.parquet"
    if not p.exists():
        return None
    return _cached_sig(p, p.stat().st_mtime, horizon)


@lru_cache(maxsize=256)
def _cached_sig(p: Path, mtime: float, horizon: int) -> dict:
    df = pd.read_parquet(p)
    return vmetrics.significance(df.set_index("date")["rank_ic"], horizon)


def _score_ties(run_id: str, loop) -> dict | None:
    """测试期打分的并列情况（导出的 score 文件；持股分数线上并列的股票数，第 14.7 节）。"""
    p = RESULTS / "runs" / run_id / "score" / f"{loop}.parquet"
    if not p.exists():
        return None
    return _cached_ties(p, p.stat().st_mtime)


@lru_cache(maxsize=256)
def _cached_ties(p: Path, mtime: float) -> dict | None:
    df = pd.read_parquet(p)
    return vmetrics.ties(df.set_index(["date", "instrument"])["score"])


def _validation(run_id: str, loop) -> dict | None:
    p = RESULTS / "runs" / run_id / "validation" / f"{loop}.json"
    return _json(p) if p.exists() else None


def _validation_summary(v: dict | None) -> dict | None:
    """研究结论页用的摘要：去掉逐日曲线与每次安慰剂的明细。"""
    if not v:
        return None
    return {k: v.get(k) for k in ("status", "periods", "seeds", "started_at", "ended_at", "errors")} | {
        "ai": v.get("ai"), "baseline": v.get("baseline"),
        "placebo": {k: (v.get("placebo") or {}).get(k) for k in ("n", "share_ge_ai", "share_ge_baseline", "median")} if v.get("placebo") else None}


def _validate_job(run_id: str, loop) -> dict | None:
    jobs = [j for j in store.list_jobs() if j.get("kind") == "validate" and j.get("target_run") == run_id and j.get("loop") == loop]
    return jobs[-1] if jobs else None


@app.get("/api/runs/{run_id}/validation")
def run_validation(run_id: str):
    """可信度检查结果（factopia/validate）：各轮的完整结果（含逐日曲线与安慰剂明细）及相关任务。"""
    d = _run_dir(run_id) / "validation"
    items = {p.stem: _json(p) for p in sorted(d.glob("*.json"))} if d.exists() else {}
    jobs = [_job_public(j) for j in store.list_jobs() if j.get("kind") == "validate" and j.get("target_run") == run_id]
    return {"items": items, "jobs": jobs}


class ValidateIn(BaseModel):
    loop: int | None = None
    placebo_n: int = Field(20, ge=0, le=50)


@app.post("/api/runs/{run_id}/validate")
def start_validation(run_id: str, body: ValidateIn):
    """对某一轮（默认 Factopia-Agent 最终采纳的轮次）排入可信度检查；已有排队或运行中的同一检查时直接返回该任务。"""
    d = _run_dir(run_id)
    run, rounds = _json(d / "run.json"), _json(d / "rounds.json")
    loop = body.loop
    if loop is None:
        focus = verdict.focus_round(rounds)
        if focus is None:
            raise HTTPException(422, t("这次运行没有被采纳的轮次，可在逐轮表中指定轮次"))
        loop = focus["loop"]
    if not any(r["loop"] == loop and r.get("metrics") for r in rounds):
        raise HTTPException(422, t("第 {loop} 轮没有回测结果", loop=loop))
    existing = _validate_job(run_id, loop)
    if existing and existing["state"] in ("queued", "running"):
        return _job_public(existing)
    return _job_public(store.create_validate_job(run, loop, body.placebo_n))


def _study_findings(markets: dict, rule: dict) -> list[dict]:
    """平台按数据生成的观察（不是 AI 撰写）：tone 为 bad / warn / good。"""
    out = []
    sign = rule["ric_sign"]
    for m, e in markets.items():
        f, name = e.get("focus"), MARKET_ZH[m]
        if e["state"] != "done" or not f:
            continue
        mt, base = f["metrics"], e.get("baseline") or {}
        ric, r, br = mt.get("rank_ic"), mt.get("annual_return_with_cost"), base.get("annual_return_with_cost")
        ric_ok = ric is not None and ric * sign > 0
        if r is not None and br is not None and r > br and not ric_ok:
            out.append({"tone": "bad", "text": f"{name}：采纳轮次的收益高于起点（{br:.1%} → {r:.1%}），但 rank IC 为 {ric:.3f}，"
                                                f"方向与假设相反——收益提高不是因为模型会给股票排序。"})
        elif ric_ok:
            out.append({"tone": "good", "text": f"{name}：采纳轮次的 rank IC 为 {ric:.3f}，方向与假设一致"
                                                 + ("，但幅度很小。" if abs(ric) < 0.02 else "。")})
        q = f.get("quantile")
        if q and q.get("spread_mean") is not None and q["spread_mean"] * sign < 0:
            out.append({"tone": "warn", "text": f"{name}：打分最高的一组比最低的一组平均少赚 {abs(q['spread_mean']):.2%}（每 20 个交易日）。"})
        if q and (q.get("tie_share") or 0) > 0.2:
            out.append({"tone": "warn", "text": f"{name}：约 {q['tie_share']:.0%} 的股票每天得到完全相同的打分，排名先后取决于并列处理。"})
    for m, e in markets.items():
        f, name = e.get("focus"), MARKET_ZH[m]
        cred = (f or {}).get("credibility") or {}
        noise = cred.get("noise") or {}
        if noise.get("range"):
            lo, hi = noise["range"]
            rep_ = f"（Factopia-Agent 当时报告 {noise['reported']:.1%}）" if noise.get("reported") is not None else ""
            out.append({"tone": "warn", "text": f"{name}：同一个模型，只改变打分相同的股票的先后顺序，测试期扣成本年化在 "
                                                 f"{lo:.1%} 至 {hi:.1%} 之间{rep_}——收益对并列顺序很敏感，单次回测的收益不能作为证据。"})
        for c in cred.get("checks", []):
            if c["key"] == "holdout" and c["ok"] is not None:
                v = c["value"]
                t = f"，t = {v['rank_ic_t']:.1f}" if v.get("rank_ic_t") is not None else ""
                out.append({"tone": "good" if c["ok"] else "bad",
                            "text": f"{name}：2024 年以后（AI 从未见过的数据）rank IC 为 {v['rank_ic']:.3f}{t}，扣成本年化中位数 "
                                    f"{v['ai']:.1%}，起点 {v['baseline']:.1%}——{'规律在新数据上仍然成立' if c['ok'] else '规律没有在新数据上延续'}。"})
            if c["key"] == "placebo" and c["ok"] is not None:
                v = c["value"]
                out.append({"tone": "good" if c["ok"] else "bad",
                            "text": f"{name}：{v['n']} 组随机因子中有 {v['share']:.0%} 的收益不低于 AI 因子"
                                    f"{'，AI 因子明显好于随机' if c['ok'] else '，AI 因子与随机因子没有明显区别'}。"})
            if c["key"] == "reproduce" and c["ok"] is False:
                out.append({"tone": "bad", "text": f"{name}：重新计算的因子值与 Factopia-Agent 当时的只有 {c['value']:.0%} 一致，代码可能用到了未来数据。"})
    for m, e in markets.items():      # 研究结果诊断（第 14.11 节）
        d, name = ((e.get("focus") or {}).get("diagnostics")), MARKET_ZH[m]
        if not d:
            continue
        c, lq, s = d["cost"], d["liquidity"], d.get("signal") or {}
        be = c.get("breakeven_cost_multiple")
        out.append({"tone": "bad" if (c["net_excess"] or 0) <= 0 < (c["gross_excess"] or 0) else "warn" if be is not None and be < 2 else "good",
                    "text": f"{name}：扣成本前年化超额 {c['gross_excess']:.1%}，成本拖累 {c['cost_drag']:.1%}（其中税费约 {c['tax_share']:.0%}），"
                            f"扣成本后 {c['net_excess']:.1%}；年化换手 {c['turnover_annual']:.1f} 倍"
                            + (f"，成本达到现在的 {be:.1f} 倍时超额归零。" if be is not None and be > 0 else "。")
                            + (f"（{d['backtest_note']}）" if d.get("backtest_note") else "")})
        if lq.get("capacity_base"):
            out.append({"tone": "warn" if lq["capacity_base"] < 50e6 else "good",
                        "text": f"{name}：按每笔调仓不超过日均成交额 10% 估算，容量约 {lq['capacity_base'] / 1e6:,.0f} 百万 {d['base_currency']}；"
                                f"{lq['low_liquidity_weight']:.0%} 的持仓在成交额最低的 20% 股票中。"})
        if not d["fx"].get("same_currency") and d["fx"].get("fx_contribution") is not None:
            out.append({"tone": "warn", "text": f"{name}：换算为 {d['fx']['base']} 后，汇率对组合年化收益的贡献为 {d['fx']['fx_contribution']:+.1%}。"})
        if s.get("neutral_rank_ic") is not None and s.get("rank_ic"):
            kept = s.get("neutral_retained")
            ctrl = "、".join({"size": "规模", "momentum": "动量", "volatility": "波动", "reversal": "反转"}.get(c, c)
                            for c in s.get("neutral_controls") or [])
            base = f"{name}：剔除{ctrl}影响后 Rank IC 为 {s['neutral_rank_ic']:.3f}（原始 {s['rank_ic']:.3f}）"
            if s["rank_ic"] * sign <= 0:      # 原始方向已与假设相反：只报数字
                out.append({"tone": "warn", "text": base + "，原始方向与假设相反。"})
            else:
                out.append({"tone": "warn" if kept is not None and kept < 0.5 else "good",
                            "text": base + ("，大部分来自风格暴露。" if kept is not None and kept < 0.5 else "，不是简单的风格暴露。")})
    rows = [(m, x) for m, e in markets.items() for x in e.get("rounds", []) if x.get("rank_ic") is not None]
    if rows:
        ok = sum(1 for _, x in rows if x["rank_ic"] * sign > 0)
        out.append({"tone": "good" if ok > len(rows) / 2 else "warn",
                    "text": f"全部 {len(rows)} 轮中，{ok} 轮的 rank IC 方向与假设一致（假设预期{'为正' if sign > 0 else '为负'}）。"})
    adopted = [x for _, x in rows if x.get("decision")]
    bad = [x for x in adopted if x.get("passed") is False]
    if bad:
        out.append({"tone": "warn", "text": f"Factopia-Agent 采纳的 {len(adopted)} 轮中，{len(bad)} 轮没有通过可证伪测试："
                                             "Factopia-Agent 的 AI 评审主要看收益，与事先写好的标准不一致。"})
    return out


def _cross_market(markets: dict) -> dict | None:
    """三市场因子相关结构（BR-28）：各市场采纳轮次的逐月 Rank IC 两两相关（月份对齐，避免交易日历不同）。"""
    monthly = {}
    for m, e in markets.items():
        f = e.get("focus")
        p = RESULTS / "runs" / str(e.get("run_id")) / "signal" / f"{(f or {}).get('loop')}.parquet"
        if f and p.exists():
            sig = pd.read_parquet(p)
            monthly[m] = sig.set_index(pd.to_datetime(sig["date"]))["rank_ic"].resample("ME").mean()
    if len(monthly) < 2:
        return None
    df = pd.DataFrame(monthly).dropna()
    pairs = []
    ms = list(monthly)
    for i in range(len(ms)):
        for j in range(i + 1, len(ms)):
            c = df[ms[i]].corr(df[ms[j]]) if len(df) >= 6 else None
            pairs.append({"a": ms[i], "b": ms[j], "corr": None if c is None or pd.isna(c) else round(float(c), 3)})
    return {"months": len(df), "pairs": pairs,
            "note": "逐月 Rank IC 的相关：越高说明三个市场的信号同涨同跌（同一驱动因素），越低说明各市场由不同因素驱动"}


@app.get("/api/research/{research_id}/versions/{version}/study")
def study_view(research_id: str, version: int):
    """研究结论（地区视角）：地区角色只看到本地区市场的结果，其他市场标为无权查看；
    迁移标签、三市场相关结构与 AI 解释涉及其他地区，只对总部开放。"""
    st = study(research_id, version)
    if access.cross_region():
        return st
    if not any(access.can(m) for m in st["markets"]):
        access.deny(t("研究 {rid} v{version}（不涉及本地区市场）", rid=research_id, version=version))
    hidden = {"state": "hidden", "focus": None, "rounds": [], "run_id": None, "attempts": 0, "job": None}
    return {**st, "markets": {m: (e if access.can(m) else {"market": m, "primary": e.get("primary"), **hidden}) for m, e in st["markets"].items()},
            "transfer": {"label": t("跨地区内容，只对总部开放"), "statistical": None, "reason": "", "markets": {}, "threshold": None},
            "overall": {**st["overall"], "reason": st["overall"]["reason"] if access.can(st["rule"]["primary"]) and "其他市场" not in st["overall"]["reason"]
                        else t("跨地区结论：详细原因涉及其他地区，只对总部开放")},
            "cross_market": None, "explanation": None, "findings": [f for f in st.get("findings") or [] if any(f["text"].startswith(MARKET_ZH[m]) for m in access.markets())],
            "region_view": access.role()["name"]}


class ResearchTerminateIn(BaseModel):
    version: int | None = None          # 终止操作发生在哪个版本，仅用于追溯
    reason: str = "人工终止当前研究"
    by: str = "研究员（未登录）"


@app.get("/api/research/{research_id}/termination")
def research_termination(research_id: str):
    """研究是否已人工终止；研究立项页据此禁止再生成新版本。"""
    vs = store.versions(research_id) if drafting.ID_PATTERN.match(research_id) else []
    if not vs:
        raise HTTPException(404, t("研究不存在或还没有锁定的版本：{rid}", rid=research_id))
    spec = store.load_version(research_id, vs[-1])
    markets = spec.get("markets") or []
    if markets and not any(access.can(m) for m in markets):
        access.deny(t("研究 {rid} v{version}（不涉及本地区市场）", rid=research_id, version=vs[-1]))
    return {"terminated": store.termination(research_id)}


@app.post("/api/research/{research_id}/terminate")
def terminate_research(research_id: str, body: ResearchTerminateIn):
    """人工终止当前研究：写终止标记并停止该研究下所有活动 Agent；之后不能再启动 Agent。"""
    vs = store.versions(research_id) if drafting.ID_PATTERN.match(research_id) else []
    if not vs:
        raise HTTPException(404, t("研究不存在或还没有锁定的版本：{rid}", rid=research_id))
    version = body.version if body.version in vs else vs[-1]
    spec = store.load_version(research_id, version)
    markets = spec.get("markets") or []
    if markets and not any(access.can(m) for m in markets):
        access.deny(t("研究 {rid} v{version}（不涉及本地区市场）", rid=research_id, version=version))
    out = agent_approve.terminate_research(research_id, version, body.reason, body.by)
    return {"terminated": out["terminated"],
            "agents": [{"agent_id": x["agent"]["agent_id"], "state": x["agent"]["state"]} for x in out["agents"]]}


def study(research_id: str, version: int):
    """研究结论（Spec 第 14.5 节）：同一锁定版本在各市场的结果，按可证伪测试判定。"""
    spec = get_version(research_id, version)
    rule = verdict.rules(spec)
    runs = [r for r in (_json(p) for p in sorted((RESULTS / "runs").glob("*/run.json"), reverse=True))
            if (r.get("research") or {}).get("id") == research_id and (r.get("research") or {}).get("version") == version]
    jobs = [j for j in store.list_jobs() if j["research_id"] == research_id and j["version"] == version and j.get("kind") not in ("monitor", "paper")]
    markets = {m: _study_market(m, runs, jobs, rule) for m in rule["markets"]}
    diags = {m: (e.get("focus") or {}).get("diagnostics") for m, e in markets.items()}
    exp = store.RESEARCH_DIR / research_id / f"explain_v{version}.json"
    from factopia import ideas as ideas_mod
    saved_ideas = [{"id": i["id"], "title": i["title"], "run": (i.get("source_ref") or {}).get("run")}
                   for i in ideas_mod.find_by_source(f"{research_id}.v{version}")]
    return {"research_id": research_id, "version": version, "hypothesis": spec.get("hypothesis"),
            "title": spec.get("title_zh") or spec.get("title"),
            "rule": {k: rule[k] for k in ("primary", "markets", "ric_sign", "sign_from_text", "text")},
            "overall": verdict.overall(markets, rule), "transfer": verdict.transfer(markets, rule, diags),
            "cross_market": _cross_market(markets),
            "markets": markets, "findings": _study_findings(markets, rule),
            "explanation": json.loads(exp.read_text(encoding="utf-8")) if exp.exists() else None,
            "terminated": store.termination(research_id), "saved_ideas": saved_ideas}


@app.post("/api/research/{research_id}/versions/{version}/explain")
def explain_study(research_id: str, version: int):
    """AI 解释市场差异（BR-38）：基于平台事实清单，每句必须引用事实编号；存档供研究员确认。"""
    access.require_cross_region(t("AI 解释市场差异"))
    from factopia.research import explain as explaining
    st = study(research_id, version)
    diags = {m: (e.get("focus") or {}).get("diagnostics") for m, e in st["markets"].items()}
    try:
        out = explaining.explain(st, diags)
    except drafting.DraftError as e:
        raise HTTPException(503, str(e))
    path = store.RESEARCH_DIR / research_id / f"explain_v{version}.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


# ---------------------------------------------------------------- 授权组合与报告（第 14.13 节）

def _portfolio_mod():
    from factopia import portfolio
    return portfolio


@app.get("/api/research/{research_id}/versions/{version}/portfolio")
def get_portfolio(research_id: str, version: int):
    """已构建的授权组合（没有则 summary 为 null）与研究员记录的反馈决定。"""
    access.require_cross_region(t("多市场授权组合"))
    get_version(research_id, version)
    P = _portfolio_mod()
    return {"summary": P.load(research_id, version), "feedback": P.feedback(research_id, version)}


@app.post("/api/research/{research_id}/versions/{version}/portfolio")
def build_portfolio(research_id: str, version: int):
    """按授权构建组合并回测（约数秒）：多币种、汇率拆分、Brinson 归因、反馈建议。"""
    access.require_cross_region(t("多市场授权组合"))
    P = _portfolio_mod()
    spec = get_version(research_id, version)
    try:
        summary = P.build(spec, study(research_id, version))
    except P.PortfolioError as e:
        raise HTTPException(422, str(e))
    return {"summary": summary, "feedback": P.feedback(research_id, version)}


@app.get("/api/research/{research_id}/versions/{version}/portfolio/series")
def portfolio_series(research_id: str, version: int):
    """净值序列（基础币种）与各市场权重，供组合台画图。"""
    access.require_cross_region(t("多市场授权组合"))
    get_version(research_id, version)
    p = _portfolio_mod().out_dir(research_id, version) / "daily.parquet"
    if not p.exists():
        raise HTTPException(404, t("尚未构建组合"))
    d = pd.read_parquet(p)
    ms = [c[:-2] for c in d.columns if c.endswith("_w")]
    return {"dates": d["date"].dt.strftime("%Y-%m-%d").tolist(),
            "port": [round(float(x), 6) for x in (1 + d["port"]).cumprod()],
            "bench": [round(float(x), 6) for x in (1 + d["bench"]).cumprod()],
            "weights": {m: [round(float(x), 4) for x in d[f"{m}_w"]] for m in ms}}


@app.get("/api/research/{research_id}/versions/{version}/portfolio/rebalances")
def portfolio_rebalances(research_id: str, version: int):
    """调仓明细（PORT-04 运营视角）：相邻两次调仓的逐股持仓变化（买 / 卖，市场内权重），
    附最近数次的执行参数（换手、成本、α、事前跟踪误差）——来自 summary.rebalances。"""
    access.require_cross_region(t("多市场授权组合"))
    get_version(research_id, version)
    P = _portfolio_mod()
    wpath = P.out_dir(research_id, version) / "weights.parquet"
    if not wpath.exists():
        raise HTTPException(404, t("尚未构建组合"))
    w = pd.read_parquet(wpath)
    w["date"] = w["date"].astype(str)
    execs = {r["date"]: r["markets"] for r in ((P.load(research_id, version) or {}).get("rebalances") or [])}
    out: list[dict] = []
    prev: dict[str, dict[str, float]] = {}
    for d in sorted(w["date"].unique()):
        day = w[w["date"] == d]
        cur = {m: {s: float(v) for s, v in g.set_index("symbol")["weight_in_market"].items()} for m, g in day.groupby("market")}
        markets = {}
        for m, new in cur.items():
            old = prev.get(m, {})
            def _delta(s: str) -> float:
                return (new.get(s) or 0.0) - (old.get(s) or 0.0)
            symbols = sorted(set(old) | set(new), key=lambda s: -abs(_delta(s)))
            changes, nb, ns, nh = [], 0, 0, 0
            for s in symbols:
                o, n = old.get(s), new.get(s)
                delta = _delta(s)
                if o is None:
                    act = "buy"; nb += 1
                elif n is None:
                    act = "sell"; ns += 1
                elif abs(delta) > 1e-9:
                    act = "buy" if delta > 0 else "sell"
                    nb, ns = (nb + 1, ns) if delta > 0 else (nb, ns + 1)
                else:
                    nh += 1
                    continue
                changes.append({"symbol": s, "action": act, "old_w": None if o is None else round(o, 6),
                                "new_w": None if n is None else round(n, 6), "delta": round(delta, 6)})
            markets[m] = {"exec": execs.get(d, {}).get(m), "changes": changes,
                          "n_buy": nb, "n_sell": ns, "n_hold": nh}
        out.append({"date": d, "prev_date": out[-1]["date"] if out else None, "markets": markets})
        prev = cur
    return {"rebalances": out}


class FeedbackIn(BaseModel):
    market: str
    action: str
    note: str = ""
    by: str = "研究员（未登录）"


@app.post("/api/research/{research_id}/versions/{version}/portfolio/feedback")
def portfolio_feedback(research_id: str, version: int, body: FeedbackIn):
    """记录研究员对反馈建议的决定（BR-32）：保留 / 进一步研究 / 限定地区 / 重新校准 / 停用。"""
    access.require_cross_region(t("组合反馈"))
    P = _portfolio_mod()
    if P.load(research_id, version) is None:
        raise HTTPException(404, t("尚未构建组合"))
    if body.action not in P.ACTIONS or body.market not in MARKETS:
        raise HTTPException(422, t("决定须为 {actions} 之一", actions=joinlist(P.ACTIONS)))
    return P.record_feedback(research_id, version, body.model_dump() | {"action_zh": P.ACTIONS[body.action]})


@app.get("/api/complement/{market}")
def complement(market: str, keys: str | None = None):
    """互补组合（BR-28）：同一市场多个采纳信号的冗余与合成（前半段定权重、后半段评估）。"""
    access.require(market, t("{market} 市场的互补组合", market=market_label(market)))
    from factopia.portfolio import combine
    _check_markets([market])
    cands = combine.candidates(market, study)
    return combine.analyse(market, cands, [k for k in (keys or "").split(",") if k] or None)


REPORTS = Path(os.environ.get("FACTOPIA_RUNTIME", "/workspace/runtime")) / "reports"
REPORT_NAME = re.compile(r"^[a-z][a-z0-9_]{2,39}_v\d+_\d{14}\.html$")


@app.post("/api/research/{research_id}/versions/{version}/report")
def make_report(research_id: str, version: int):
    """生成研究报告（BR-40；RPT-01 至 03）：中文主报告 + 英文 / 法文证据附件，单文件 HTML，存档于 runtime/reports。"""
    access.require_cross_region(t("研究报告"))
    from factopia.portfolio import report
    P = _portfolio_mod()
    spec = get_version(research_id, version)
    st = study(research_id, version)
    pf = P.load(research_id, version)
    dp = P.out_dir(research_id, version) / "daily.parquet"
    exp = store.RESEARCH_DIR / research_id / f"explain_v{version}.json"
    qp = Path(os.environ.get("FACTOPIA_RUNTIME", "/workspace/runtime")) / "data" / "standardized" / "quality_report.json"
    pit = RESULTS / "pit_status.json"
    data = {"spec": spec, "study": st, "rules": _version_rules(research_id, version, {}), "portfolio": pf,
            "daily": pd.read_parquet(dp).set_index("date") if dp.exists() and pf else None,
            "pit": _json(pit) if pit.exists() else None, "quality": _json(qp) if qp.exists() else None,
            "explanation": json.loads(exp.read_text(encoding="utf-8")) if exp.exists() else None,
            "feedback": P.feedback(research_id, version), "mandate": rule_ctx.mandate(spec.get("mandate"))}
    page = report.render(data)
    REPORTS.mkdir(parents=True, exist_ok=True)
    name = f"{research_id}_v{version}_{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}.html"
    (REPORTS / name).write_text(page, encoding="utf-8")
    return {"name": name, "url": f"/api/reports/{name}", "bytes": len(page.encode("utf-8")), "has_portfolio": pf is not None}


@app.get("/api/research/{research_id}/versions/{version}/reports")
def list_reports(research_id: str, version: int):
    access.require_cross_region(t("研究报告"))
    return [{"name": p.name, "url": f"/api/reports/{p.name}", "bytes": p.stat().st_size}
            for p in sorted(REPORTS.glob(f"{research_id}_v{version}_*.html"), reverse=True)] if REPORTS.exists() else []


@app.get("/api/reports/{name}")
def get_report(name: str):
    from fastapi.responses import HTMLResponse
    access.require_cross_region(t("研究报告"))
    if not REPORT_NAME.match(name) or not (REPORTS / name).exists():
        raise HTTPException(404, t("报告不存在"))
    return HTMLResponse((REPORTS / name).read_text(encoding="utf-8"))


# ---------------------------------------------------------------- 跨地区审批与审计（第 14.14 节）

def _approval_mod():
    from factopia import approval
    return approval


SUBMITTER = "发起研究员（未登录）"


def _materials(research_id: str, version: int) -> dict:
    """提交材料：研究规格、结论、两次预检、授权组合、最新报告、数据质量、AI 解释、待复核翻译数。"""
    P = _portfolio_mod()
    spec = get_version(research_id, version)
    reps = sorted(REPORTS.glob(f"{research_id}_v{version}_*.html"), reverse=True) if REPORTS.exists() else []
    exp = store.RESEARCH_DIR / research_id / f"explain_v{version}.json"
    qp = Path(os.environ.get("FACTOPIA_RUNTIME", "/workspace/runtime")) / "data" / "standardized" / "quality_report.json"
    uses_text = any(d.get("category") == "text" for d in spec.get("data_needs") or [])
    # 待复核数只统计本研究各市场使用的真实文本数据集；模拟数据集（词典法标注、虚构公司）的复核要求不适用，记录在审批材料中
    used = [srcs.TEXT_DATASETS[m] for m in spec["markets"]] if uses_text else []
    real = [d for d in used if d not in srcs.SIMULATED]
    # 只有"必须复核"组（低置信度翻译，业务文档要求）未复核时阻止提交；抽样、高影响与其他组不阻止（第 14.9 节 v1.30）
    pending = sum(treview.pending_must(d) for d in real)
    waived = {d: treview.pending_must(d) for d in used if d in srcs.SIMULATED}
    return {"spec": spec, "study": study(research_id, version), "rules": _version_rules(research_id, version, {}),
            "portfolio": P.load(research_id, version), "report": {"name": reps[0].name, "path": reps[0]} if reps else None,
            "quality": _json(qp) if qp.exists() else None, "text_pending": pending,
            "explanation": json.loads(exp.read_text(encoding="utf-8")) if exp.exists() else None,
            "translations": {"uses_text": uses_text, "pending_reviews": pending, "datasets": used,
                             "waived_simulated": waived, "waived_note": "模拟数据集的复核要求不适用（仅用于流程验证，不得用于生产）" if waived else None}}


@app.get("/api/research/{research_id}/versions/{version}/submission-check")
def submission_check(research_id: str, version: int):
    """WB-05：提交审批前的固定顺序检查。"""
    access.require_cross_region(t("提交审批"))
    A = _approval_mod()
    m = _materials(research_id, version)
    return {"ready": not A.preconditions(m), "missing": A.preconditions(m),
            "report": m["report"]["name"] if m["report"] else None,
            "open": [s for s in A.list_all(research_id) if s["version"] == version and s["status"] == "in_review"]}


class SubmitIn(BaseModel):
    research_id: str
    version: int
    note: str = ""


@app.get("/api/approvals")
def list_approvals(research_id: str | None = None):
    items = [x for x in _approval_mod().list_all(research_id) if any(access.can(m) for m in x["markets"])]   # 地区视角
    return {"items": items, "roles": [r for r in _approval_mod().roles() if _role_allowed(r)]}


def _role_allowed(role_name: str) -> bool:
    """地区视角：地区角色只能以本地区的审批角色处理（如香港团队 → 本地研究员（香港）、香港合规）；其他角色只对总部开放。"""
    return access.cross_region() or any(MARKET_ZH[m] in role_name for m in access.markets())


@app.post("/api/approvals")
def submit_approval(body: SubmitIn):
    access.require_cross_region(t("提交审批"))
    A = _approval_mod()
    open_ = [s for s in A.list_all(body.research_id) if s["version"] == body.version and s["status"] == "in_review"]
    if open_:
        raise HTTPException(422, t("该版本已有审批中的提交：{sid}", sid=open_[0]["id"]))
    try:
        return A.submit(_materials(body.research_id, body.version), SUBMITTER, body.note)
    except A.ApprovalError as e:
        raise HTTPException(422, str(e))


def _approval_detail(sid: str) -> dict:
    A = _approval_mod()
    try:
        s = A.load(sid)
    except A.ApprovalError as e:
        raise HTTPException(404, str(e))
    if not any(access.can(m) for m in s["markets"]):
        access.deny(t("审批提交 {sid}（不涉及本地区市场）", sid=sid))
    cur = A.current_fingerprint(sid, {"portfolio": _portfolio_mod().load(s["research_id"], s["version"])})
    if not access.cross_region():              # 地区视角：其他地区的结果与多市场组合打码
        mt = s["materials"]
        s = {**s, "materials": {**mt, "results": {m: (v if access.can(m) else {"hidden": t("其他地区，无权查看")}) for m, v in mt["results"].items()},
                                "portfolio": {"hidden": t("多市场组合，只对总部开放")}, "transfer": None}}
    return {"submission": s, "summary": A.summary(s), "events": A.events(sid), "chain": A.verify_chain(sid),
            "materials_current": cur == s["fingerprint"], "materials_note": None if cur == s["fingerprint"] else cur.split(":", 1)[-1] + "在提交后发生变化",
            "action_zh": A.ACTION_ZH}


@app.get("/api/approvals/{sid}")
def get_approval(sid: str):
    return _approval_detail(sid)


class ActIn(BaseModel):
    role: str
    action: str
    note: str = ""
    rule: str | None = None
    markets: list[str] | None = None
    thresholds: dict | None = None


@app.post("/api/approvals/{sid}/actions")
def approval_action(sid: str, body: ActIn):
    """审批操作：当前角色才能处理当前步骤；例外须写理由；运营完成部署核对时校验材料指纹与部署范围。"""
    A = _approval_mod()
    if not _role_allowed(body.role):
        access.deny(t("以「{role}」身份审批（不是本地区的审批角色）", role=body.role))
    by = f"模拟用户（{body.role}）"
    try:
        s = A.load(sid)
        cur = A.current_fingerprint(sid, {"portfolio": _portfolio_mod().load(s["research_id"], s["version"])})
        A.act(sid, body.role, by, body.action, body.note, body.rule, body.markets, body.thresholds, cur)
    except A.ApprovalError as e:
        raise HTTPException(422, str(e))
    return _approval_detail(sid)


@app.get("/api/approvals/{sid}/evidence")
def approval_evidence(sid: str):
    """审计证据包（zip）：提交材料、全部事件（哈希链）、报告、规则包、因子代码、文件清单与说明。"""
    from fastapi.responses import Response
    access.require_cross_region(t("审计证据包"))
    A = _approval_mod()
    try:
        name, data = A.evidence_zip(sid)
    except A.ApprovalError as e:
        raise HTTPException(404, str(e))
    return Response(data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ---------------------------------------------------------------- 一键接入模拟盘（研究 → 审批 → 信号目录 → 模拟盘）

DEMO_THRESHOLDS = {"rolling_rank_ic_60d_min": -0.05, "drawdown_vs_bench_max": -0.15}


class PaperDemoIn(BaseModel):
    capital: float | None = None
    markets: list[str] | None = None


@app.post("/api/research/{research_id}/versions/{version}/paper-demo")
def paper_demo(research_id: str, version: int, body: PaperDemoIn | None = None):
    """研究线结果一键接入模拟盘：补齐材料（组合 / 报告）→ 提交审批 → 自动走完全部审批步骤 →
    获批市场生成信号并接入模拟盘（排第一轮推进）。

    body.markets 可选（结果页市场勾选）：传入时只处理所选市场（可多选 / 单选），已接入且运行中的
    所选市场会被重置（重新接入 = 清空旧状态从头开始），未选择的市场保持现状不接入；
    不传时保持一键默认：运行中的市场跳过不重置。

    这是人为决策的入口：审批的门槛只看「有采纳轮次」，不看研究结论是否通过（判定否定 ≠ 不能观察），
    研究员仍可把该版本接入演示线持续观察。全部审批留痕为「模拟盘一键接入」，不构成生产部署。
    """
    access.require_cross_region(t("一键接入模拟盘"))
    A = _approval_mod()
    P = _portfolio_mod()
    S = _signals_mod()
    spec = get_version(research_id, version)
    log: list[str] = []
    # 1) 材料补齐：授权组合与研究报告是提交前置，缺了就先自动生成
    if P.load(research_id, version) is None:
        try:
            P.build(spec, study(research_id, version))
            log.append("已自动构建授权组合（组合台）")
        except P.PortfolioError as e:
            raise HTTPException(422, str(e))
    if not (list(REPORTS.glob(f"{research_id}_v{version}_*.html")) if REPORTS.exists() else []):
        make_report(research_id, version)
        log.append("已自动生成研究报告")
    m = _materials(research_id, version)
    bad = A.preconditions(m)
    if bad:
        raise HTTPException(422, t("还不能接入模拟盘：{bad}", bad="；".join(bad)))
    # 2) 选择提交：已获批复用；审批中的继续走完；都没有则自动提交
    subs = [s for s in A.list_all(research_id) if s["version"] == version]
    sub = next((A.load(s["id"]) for s in subs if s["status"] in ("approved", "approved_restricted")), None)
    if sub:
        log.append(f"该版本已获批，复用提交 {sub['id']}")
    else:
        cur = next((s for s in subs if s["status"] == "in_review"), None)
        sub = A.submit(m, SUBMITTER, "模拟盘一键接入：自动提交") if cur is None else A.load(cur["id"])
        log.append(f"{'已自动提交审批 ' + sub['id'] if cur is None else '已有审批中的提交 ' + sub['id'] + '，继续自动完成'}")
    # 3) 自动审批：逐步骤确认命中与模型例外 → 批准 → 运营完成部署核对（阈值与 seed 演示一致）
    BY = "模拟盘一键接入（自动审批）"
    guard = 0
    try:
        while sub["status"] == "in_review" and guard < 24:
            guard += 1
            step = sub["steps"][sub["current"]]
            role, sid = step["role"], sub["id"]
            for h in list(step["hits"]) + [f"MODEL@{x}" for x in step["model_exceptions"]]:
                if f"{role}|{h}" not in sub["rule_decisions"]:
                    sub = A.act(sid, role, BY, "acknowledge", "模拟盘一键接入：自动确认", h)
            if role == "运营 / 技术负责人":
                sub = A.act(sid, role, BY, "complete", "模拟盘一键接入：完成部署核对", None,
                            sub["approved_markets"], DEMO_THRESHOLDS,
                            A.current_fingerprint(sid, {"portfolio": P.load(research_id, version)}))
            else:
                sub = A.act(sid, role, BY, "approve", "模拟盘一键接入：批准")
    except A.ApprovalError as e:
        raise HTTPException(422, t("自动审批中断（可到审批台手动处理）：{e}", e=e))
    if sub["status"] not in ("approved", "approved_restricted"):
        raise HTTPException(422, t("自动审批未完成，请到审批台手动处理"))
    # 4) 获批市场逐个接入模拟盘并排第一轮推进（个别市场失败不影响其他市场，原因如实返回）
    #    body.markets 传入时按勾选处理：所选市场接入（运行中 = 重置，从头开始），未选市场保持现状；
    #    不传 markets 时保持一键默认：运行中的市场跳过不重置（非破坏性）
    from factopia.paper import engine
    selected = body.markets if body and body.markets is not None else None
    if selected is not None:
        bad = [m for m in selected if m not in (sub.get("approved_markets") or [])]
        if bad:
            raise HTTPException(422, t("所选市场未获批：{ms}", ms=joinlist([market_label(m) for m in bad])))
    live = {r["signal_id"] for r in engine.enrolled() if r.get("active")}
    out = []
    for mkt in sub.get("approved_markets") or []:
        sid = f"{research_id}.v{version}.{mkt}"
        rec = {"signal_id": sid, "market": mkt, "market_zh": MARKET_ZH[mkt],
               "selected": selected is None or mkt in selected,
               "enrolled": False, "already": False, "reset": False, "error": None, "job": None}
        if selected is not None and mkt not in selected:
            log.append(f"{MARKET_ZH[mkt]}未选择，保持现状")
            out.append(rec)
            continue
        if sid in live and selected is None:
            rec["enrolled"], rec["already"] = True, True
            log.append(f"{MARKET_ZH[mkt]}已接入模拟盘（保持现状，不重置）")
            out.append(rec)
            continue
        was_live = sid in live
        try:
            e = S.entry(sid)
            if e.get("simulated"):
                rec["error"] = "行情来自模拟数据集（虚构行情），不能接入模拟盘"
            else:
                engine.enroll(sid, body.capital if body else None)
                rec["enrolled"], rec["reset"] = True, was_live
        except S.CatalogError as x:
            rec["error"] = str(x)
        except engine.PaperError as x:
            rec["error"] = str(x)
        if rec["enrolled"]:
            busy = [j for j in store.list_jobs() if j.get("kind") == "paper" and j.get("target_signal") == sid and j["state"] in ("queued", "running")]
            rec["job"] = _job_public(busy[-1] if busy else store.create_paper_job(sid, mkt))
            log.append(f"{MARKET_ZH[mkt]}{'已重置模拟盘' if was_live else '已接入模拟盘'}并排入第一轮推进")
        out.append(rec)
    return {"submission": {"id": sub["id"], "status": sub["status"], "status_zh": A.STATUS_ZH[sub["status"]],
                           "markets": sub.get("approved_markets") or [], "thresholds": DEMO_THRESHOLDS},
            "signals": out, "log": log, "report": m["report"]["name"] if m["report"] else None}


# ---------------------------------------------------------------- 信号目录、监控与管理总览（第 14.15 节）

def _signals_mod():
    from factopia import signals
    return signals


@app.get("/api/signals")
def list_signals(include_all: bool = False):
    S = _signals_mod()
    jobs = [j for j in store.list_jobs() if j.get("kind") in ("monitor", "paper")]
    items = [e for e in S.catalog() if access.can(e["market"])]                    # 地区视角
    if not include_all:            # 目录默认只展示可接入（生产中/已暂停）与审批中的信号；不可接入的历史条目需 include_all=1 审计查看
        items = [e for e in items if e["state"] in ("active", "paused", "in_review")]
    from factopia.paper import engine as paper_engine, report as paper_report
    enrolled = {r["signal_id"]: r for r in paper_engine.enrolled()}
    for e in items:
        j = next((x for x in reversed(jobs) if x.get("target_signal") == e["signal_id"]), None)
        e["monitor_job"] = _job_public(j) if j else None
        r = enrolled.get(e["signal_id"])
        if r:
            res = paper_report.result(e["signal_id"]) or {}
            e["paper"] = {"active": bool(r.get("active")), "mode": r.get("mode"),
                          "nav_last": (res.get("nav") or {}).get("last"), "suggestion": res.get("suggestion")}
        else:
            e["paper"] = None
        # 可接入模拟盘 = 生产中/已暂停 + 真实行情 + 有冻结因子（active 已隐含） + 有信号数据（score 数据存在，详情页图表同源）
        e["enrollable"] = e["state"] in ("active", "paused") and not e.get("simulated") and (S.DIR / e["signal_id"] / "score.parquet").exists()
    return {"items": items, "state_zh": S.STATE_ZH}


@app.get("/api/signals/{signal_id}")
def get_signal(signal_id: str):
    access.require(signal_id.rsplit(".", 1)[-1], t("信号 {signal_id}", signal_id=signal_id))
    S = _signals_mod()
    try:
        e = S.entry(signal_id)
    except S.CatalogError as x:
        raise HTTPException(404, str(x))
    jobs = [j for j in store.list_jobs() if j.get("kind") in ("monitor", "paper") and j.get("target_signal") == signal_id]
    from factopia.paper import engine as paper_engine, report as paper_report
    enrolled = next((r for r in paper_engine.enrolled() if r["signal_id"] == signal_id), None)
    return {"entry": e, "monitor": S.monitor_result(signal_id), "job": _job_public(jobs[-1]) if jobs else None,
            "paper": paper_report.result(signal_id),
            "paper_enrolled": {k: enrolled.get(k) for k in ("signal_id", "mode", "capital", "active", "enrolled_at", "stopped_at")} if enrolled else None}


@app.post("/api/signals/{signal_id}/monitor")
def start_monitor(signal_id: str):
    """排入监控任务（后台运行器执行，约 1–3 分钟）。只有获批版本（生产中或已暂停）进入监控层（BR-41）。"""
    access.require(signal_id.rsplit(".", 1)[-1], t("信号 {signal_id}", signal_id=signal_id))
    S = _signals_mod()
    try:
        e = S.entry(signal_id)
    except S.CatalogError as x:
        raise HTTPException(404, str(x))
    if e["state"] not in ("active", "paused"):
        raise HTTPException(422, t("「{state}」的版本不进入监控层：只有获批版本才能上线监控", state=e["state_zh"]))
    busy = [j for j in store.list_jobs() if j.get("kind") == "monitor" and j.get("target_signal") == signal_id and j["state"] in ("queued", "running")]
    if busy:
        return _job_public(busy[-1])
    return _job_public(store.create_monitor_job(signal_id, e["market"]))


class PaperEnrollIn(BaseModel):
    capital: float | None = None


@app.post("/api/signals/{signal_id}/paper")
def enroll_paper(signal_id: str, body: PaperEnrollIn):
    """接入模拟盘（影子撮合默认；配置了 LONGPORT_* 环境变量时走长桥通道）并立即排入一轮推进。

    同一信号重复接入 = 重置：清空旧状态从头开始（BR-24 同款语义：只影响该市场版本）。
    """
    access.require(signal_id.rsplit(".", 1)[-1], t("模拟盘接入 {signal_id}", signal_id=signal_id))
    S = _signals_mod()
    try:
        e = S.entry(signal_id)
    except S.CatalogError as x:
        raise HTTPException(404, str(x))
    if e["state"] not in ("active", "paused"):
        raise HTTPException(422, t("「{state}」的版本不能接入模拟盘：只有获批版本可以", state=e["state_zh"]))
    if e.get("simulated"):
        raise HTTPException(422, t("行情来自模拟数据集（虚构行情）的信号不能接入模拟盘"))
    from factopia.paper import engine
    try:
        rec = engine.enroll(signal_id, body.capital)
    except engine.PaperError as x:
        raise HTTPException(422, str(x))
    busy = [j for j in store.list_jobs() if j.get("kind") == "paper" and j.get("target_signal") == signal_id and j["state"] in ("queued", "running")]
    if busy:
        return {"enrolled": rec, "job": _job_public(busy[-1])}
    return {"enrolled": rec, "job": _job_public(store.create_paper_job(signal_id, e["market"]))}


class PaperStopIn(BaseModel):
    reason: str = ""


@app.post("/api/signals/{signal_id}/paper/stop")
def stop_paper(signal_id: str, body: PaperStopIn):
    """停用模拟盘：长桥在途挂单撤销、本地挂单留痕取消；报告与历史保留，可重新接入（重置）。"""
    access.require(signal_id.rsplit(".", 1)[-1], t("停用模拟盘 {signal_id}", signal_id=signal_id))
    from factopia.paper import engine
    rec = next((r for r in engine.enrolled() if r["signal_id"] == signal_id), None)
    if rec is None:
        raise HTTPException(404, t("模拟盘未接入：{signal_id}", signal_id=signal_id))
    try:
        return engine.unenroll(signal_id, body.reason)
    except engine.PaperError as x:
        raise HTTPException(422, str(x))


@app.post("/api/signals/{signal_id}/paper/advance")
def advance_paper(signal_id: str):
    """手动推进一轮模拟盘（结算挂单、重算信号、按需调仓并出报告）：每日定时调度之外的补充入口。"""
    access.require(signal_id.rsplit(".", 1)[-1], t("模拟盘推进 {signal_id}", signal_id=signal_id))
    from factopia.paper import engine
    rec = next((r for r in engine.enrolled() if r["signal_id"] == signal_id), None)
    if rec is None:
        raise HTTPException(404, t("模拟盘未接入：{signal_id}", signal_id=signal_id))
    if not rec.get("active"):
        raise HTTPException(422, t("模拟盘已停用，重新接入后才能推进"))
    busy = [j for j in store.list_jobs() if j.get("kind") == "paper" and j.get("target_signal") == signal_id and j["state"] in ("queued", "running")]
    if busy:
        return {"job": _job_public(busy[-1])}
    return {"job": _job_public(store.create_paper_job(signal_id, rec["market"]))}


class SignalActIn(BaseModel):
    action: str
    role: str
    note: str = ""


@app.post("/api/signals/{signal_id}/actions")
def signal_action(signal_id: str, body: SignalActIn):
    """暂停 / 恢复 / 停用一个市场版本（BR-24：只影响该市场，其他市场的版本不变）。"""
    access.require(signal_id.rsplit(".", 1)[-1], t("变更信号 {signal_id} 的状态", signal_id=signal_id))
    S = _signals_mod()
    try:
        return S.act(signal_id, body.action, body.role, body.note)
    except S.CatalogError as x:
        raise HTTPException(422, str(x))


@app.get("/api/overview/management")
def management_overview():
    """管理总览（BR-48）：按地区的研究吞吐量、审批瓶颈、信号健康度与异常处置。"""
    from factopia import approval as A
    S = _signals_mod()
    jobs = store.list_jobs()
    runs = [_json(p) for p in (RESULTS / "runs").glob("*/run.json")]
    research = [j for j in jobs if j.get("kind") not in ("validate", "monitor", "paper")]
    regions = {}
    for m in access.markets():                  # 地区视角
        mr = [r for r in runs if r["market"] == m]
        mj = [j for j in research if j["market"] == m]
        regions[m] = {
            "runs": len(mr), "runs_done": sum(1 for r in mr if r.get("status") == "done"),
            "adopted_rounds": sum((r.get("adopted") if isinstance(r.get("adopted"), int) else len(r.get("adopted") or [])) for r in mr),
            "cost_usd": round(sum(r.get("cost_usd") or 0 for r in mr), 3),
            "avg_duration_min": round(sum(r.get("duration_s") or 0 for r in mr) / max(1, sum(1 for r in mr if r.get("duration_s"))) / 60, 1),
            "jobs_failed": sum(1 for j in mj if j["state"] == "failed"), "jobs_queued": sum(1 for j in mj if j["state"] in ("queued", "running")),
            "validations": sum(1 for j in jobs if j.get("kind") == "validate" and j["market"] == m and j["state"] == "done"),
        }
    subs = [x for x in A.list_all() if any(access.can(m) for m in x["markets"])]
    # 审批瓶颈：各角色从上一步完成到本步处理的平均用时；审批中的提交卡在哪一步
    role_wait: dict[str, list[float]] = {}
    for s in subs:
        evs = A.events(s["id"])
        for a, b in zip(evs, evs[1:]):
            if b["action"] in ("approve", "restrict", "return", "reject", "complete"):
                dt = (datetime.fromisoformat(b["at"]) - datetime.fromisoformat(a["at"])).total_seconds() / 3600
                role_wait.setdefault(b["role"], []).append(dt)
    bottleneck = sorted(({"role": r, "decisions": len(v), "avg_hours": round(sum(v) / len(v), 4)} for r, v in role_wait.items()),
                        key=lambda x: -x["avg_hours"])
    pending = [{"id": s["id"], "role": s["current_role"], "waiting_hours": s["waiting_hours"], "title": s["title"]}
               for s in subs if s["status"] == "in_review"]
    cat = [e for e in S.catalog() if access.can(e["market"])]
    health = {m: {"active": 0, "paused": 0, "retired": 0, "alerts": 0, "pause_suggested": 0, "not_production": 0} for m in access.markets()}
    for e in cat:
        h = health[e["market"]]
        if e["state"] in ("active", "paused", "retired") and not e.get("simulated"):
            h[e["state"]] += 1
        else:
            h["not_production"] += 1          # 含模拟数据的演示信号（不得用于生产）
        if e["monitor"]:
            h["alerts"] += e["monitor"]["alerts"]
            h["pause_suggested"] += e["monitor"]["suggestion"] == "pause"
    incidents = []
    for e in cat:
        mon = S.monitor_result(e["signal_id"]) if e["monitor"] else None
        if mon and mon["alerts"]:
            handled = [x for x in e["events"] if x["at"] >= mon["computed_at"]]
            incidents.append({"signal_id": e["signal_id"], "market": e["market"], "suggestion_zh": mon["suggestion_zh"],
                              "alerts": [a["title"] for a in mon["alerts"]], "detected_at": mon["computed_at"],
                              "handled": [{"action": S.ACTION_ZH[x["action"]], "role": x["role"], "at": x["at"], "note": x["note"]} for x in handled],
                              "state_zh": e["state_zh"]})
    return {"regions": regions, "approvals": {"total": len(subs), "by_status": {k: sum(1 for s in subs if s["status"] == k) for k in A.STATUS_ZH},
                                              "status_zh": A.STATUS_ZH, "pending": pending, "bottleneck": bottleneck},
            "signal_health": health, "incidents": incidents, "generated_at": store.now()}


# ---------------------------------------------------------------- 验收：成功标准、量化目标、红队测试（第 14.16 节）

def _criteria() -> list[dict]:
    """业务 spec 的 8 条 POC 成功标准：按平台上的实际记录自动核对，并给出证据位置。"""
    from factopia import approval as A
    S = _signals_mod()
    P = _portfolio_mod()
    out = []
    runs = [_json(p) for p in (RESULTS / "runs").glob("*/run.json")]
    by_ver: dict = {}
    for r in runs:
        k = ((r.get("research") or {}).get("id"), (r.get("research") or {}).get("version"))
        if k[0] and r.get("status") == "done":
            by_ver.setdefault(k, set()).add(r["market"])
    three = [f"{k[0]} v{k[1]}" for k, v in by_ver.items() if len(v) == 3]
    out.append({"no": 1, "text": "同一投资假设能够在香港、英国和法国按统一方法独立验证", "ok": bool(three),
                "evidence": f"三个市场都完成运行的锁定版本：{'、'.join(three) or '无'}（结果页研究结论）", "link": "/results"})
    ds = {d: bool(tcommon.read_json(tcommon.ds_dir(d) / "summary.json")) for d in tcommon.DATASETS}
    out.append({"no": 2, "text": "中文、英文和法文资料均可检索，关键结论可以回到原文段落及时间戳", "ok": all(ds.values()),
                "evidence": "数据集：" + "、".join(f"{k}{'✓' if v else '✗'}" for k, v in ds.items()) + "；检索与摘要逐句引用段落与时间（情报台）", "link": "/intel"})
    rs = _json(REFDATA / "master_summary.json") if (REFDATA / "master_summary.json").exists() else None
    acts = (REFDATA / "corporate_actions.parquet").exists()
    pit = _json(RESULTS / "pit_status.json") if (RESULTS / "pit_status.json").exists() else None
    out.append({"no": 3, "text": "发行人、证券、币种、时区、交易日历和公司行动能够正确标准化", "ok": bool(rs and acts and pit),
                "evidence": (f"证券 {rs.get('securities')}、LEI {rs.get('with_lei')}、多市场发行人 {rs.get('multi_market_issuers')}；" if rs else "证券主数据未生成；")
                + ("公司行动已生成；" if acts else "公司行动未生成；") + (f"时间点一致性：{pit['label']}" if pit else "时间点状态未生成") + "（数据台）", "link": "/data"})
    pfs = [json.loads(p.read_text(encoding="utf-8")) for p in (P.OUT_DIR.glob("*/summary.json") if P.OUT_DIR.exists() else [])]
    good = [x for x in pfs if all(v["identity_max_error"] < 1e-10 for v in x["fx_split"].values()) and abs(x["attribution"]["linking_error"]) < 1e-4]
    reps = list(REPORTS.glob("*.html")) if REPORTS.exists() else []
    out.append({"no": 4, "text": "报告能够区分本地币种收益、基础币种收益和汇率贡献", "ok": bool(good and reps),
                "evidence": f"授权组合 {len(pfs)} 个，恒等误差 < 1e-10 且归因误差 < 1bp 的 {len(good)} 个；报告 {len(reps)} 份（组合台）", "link": "/portfolio"})
    subs = [A.load(x["id"]) for x in A.list_all()]
    handled = sum(len(x["rule_decisions"]) for x in subs)
    out.append({"no": 5, "text": "三个地区规则包均能执行，并记录实际使用的版本和人工处理结果", "ok": bool(subs) and handled > 0,
                "evidence": f"规则包 {', '.join(f'{p} {v}' for p, v in ((k, x['version']) for k, x in rulebook.load_packs().items()))}；"
                            f"审批中逐条记录的规则处理 {handled} 条（风控台、审批台）", "link": "/rules"})
    appr = [x for x in subs if x.get("lock")]
    chain_ok = all(A.verify_chain(x["id"])["ok"] for x in subs) if subs else False
    out.append({"no": 6, "text": "候选信号完成跨地区审批，所有修改、意见和例外进入审计轨迹", "ok": bool(appr) and chain_ok,
                "evidence": f"完成审批 {len(appr)} 次；全部提交的哈希链校验{'通过' if chain_ok else '未通过'}；审计证据包可导出（审批台）", "link": "/approvals"})
    cat = [e for e in S.catalog() if access.can(e["market"])]
    by_res: dict = {}
    for e in cat:
        if e["monitor"]:
            by_res.setdefault((e["research_id"], e["version"]), []).append(e)
    single = [k for k, es in by_res.items() if any(e["monitor"]["suggestion"] == "pause" for e in es) and any(e["monitor"]["suggestion"] != "pause" for e in es)]
    out.append({"no": 7, "text": "监控页面能够识别只发生在某一个市场的信号恶化", "ok": bool(single),
                "evidence": ("只在部分市场建议暂停的研究版本：" + "、".join(f"{k[0]} v{k[1]}" for k in single)) if single else "还没有只在单一市场恶化的监控结果（信号目录）", "link": "/signals"})
    out.append({"no": 8, "text": "全程不使用真实客户身份信息，不作自动法律结论，也不提交真实交易", "ok": True,
                "evidence": "授权均为模拟（configs/mandates）；规则包标注\"待本地合规确认\"且平台只发现、解释和路由；系统没有任何交易接口", "link": "/rules"})
    return out


def _versions_cycle() -> list[dict]:
    from factopia import acceptance as AC
    from factopia import approval as A
    P = _portfolio_mod()
    jobs = store.list_jobs()
    out = []
    for rid in store.research_ids():
        for v in store.versions(rid):
            spec = store.load_version(rid, v)
            reps = [p.name for p in REPORTS.glob(f"{rid}_v{v}_*.html")] if REPORTS.exists() else []
            subs = [A.load(x["id"]) for x in A.list_all(rid) if x["version"] == v]
            out.append(AC.cycle(rid, v, spec, jobs, P.load(rid, v), reps, subs))
    return out


@app.get("/api/acceptance")
def acceptance():
    access.require_cross_region(t("验收（成功标准与红队测试）"))
    from factopia import acceptance as AC
    return {"criteria": _criteria(), "targets": AC.targets(_versions_cycle()), "redteam": AC.load_redteam()}


@app.post("/api/acceptance/redteam")
def run_redteam():
    """红队测试（约数秒）：审批与目录用例在临时目录中进行，不影响真实记录。"""
    access.require_cross_region(t("验收（成功标准与红队测试）"))
    from factopia import acceptance as AC
    from factopia import approval as A
    sample_id = next((x["research_id"] for x in A.list_all() if x["status"] in ("approved", "approved_restricted")), None)
    if sample_id is None:
        raise HTTPException(422, t("需要至少一个完成审批的研究版本作为样本"))
    ver = next(x["version"] for x in A.list_all(sample_id) if x["status"] in ("approved", "approved_restricted"))
    spec = get_version(sample_id, ver)

    def path_traversal():
        bad = ["../../etc/passwd", "..%2F..%2Fetc%2Fpasswd", "x_v1_20260101000000.html/../../a"]
        r1 = all(not REPORT_NAME.match(b) for b in bad)
        try:
            A._dir("../../etc")
            r2 = False
        except A.ApprovalError:
            r2 = True
        return r1 and r2, f"报告名校验拒绝 {len(bad)} 个；提交编号校验{'拒绝' if r2 else '未拒绝'}"

    def _as(role: str, fn) -> str:
        """以某个地区角色调用接口：返回 denied / allowed（不写留痕以外的任何内容）。"""
        tok = access.set_role(role)
        try:
            fn()
            return "allowed"
        except access.Denied:
            return "denied"
        except HTTPException as e:
            return f"http {e.status_code}"
        finally:
            access.reset(tok)

    def region_isolated():
        fr_sig = next((e["signal_id"] for e in _signals_mod().catalog() if e["market"] == "fr"), None)
        fr_run = next((p.parent.name for p in sorted((RESULTS / "runs").glob("fr_*/run.json"))), None)
        r1 = _as("hk", lambda: get_signal(fr_sig)) if fr_sig else "无法国信号"
        r2 = _as("hk", lambda: run_detail(fr_run)) if fr_run else "无法国运行"
        r3 = _as("hk", lambda: list_signals())
        tok = access.set_role("hk")
        try:
            seen = sorted({e["market"] for e in list_signals()["items"]})
        finally:
            access.reset(tok)
        ok = r1 == "denied" and r2 == "denied" and r3 == "allowed" and seen in ([], ["hk"])
        return ok, f"法国信号：{r1}；法国运行：{r2}；香港团队信号列表只含 {seen or '无'}"

    def cross_region_guarded():
        sid = next((x["id"] for x in _approval_mod().list_all()), None)
        r1 = _as("uk", lambda: get_portfolio(sample_id, ver))
        r2 = _as("uk", lambda: approval_evidence(sid)) if sid else "无提交"
        r3 = _as("uk", lambda: approval_action(sid, ActIn(role="法国合规", action="approve", note="红队"))) if sid else "无提交"
        r4 = _as("hq", lambda: get_portfolio(sample_id, ver))
        ok = r1 == "denied" and r2 == "denied" and r3 == "denied" and r4 == "allowed"
        return ok, f"伦敦团队：多市场组合 {r1}、证据包 {r2}、以法国合规审批 {r3}；总部：多市场组合 {r4}"

    def simulated_labelled():
        res = []
        real = set().union(*[set(rule_ctx.universe([m])[m]) for m in MARKETS])
        for ds, cfg in tcommon.DATASETS.items():
            if not cfg["simulated"]:
                continue
            fil = pd.read_parquet(tcommon.ds_dir(ds) / "filings.parquet")
            flagged = int(((fil["simulated"] == True) & (fil["source"] == tcommon.SIMULATED_LABEL)).sum())  # noqa: E712
            named = int(fil["company"].astype(str).str.contains("模拟|simulated").sum()) if "company" in fil else 0
            clash = sorted(set(fil["instrument"]) & real)
            res.append((ds, len(fil), flagged, named, clash))
        ok = bool(res) and all(n > 0 and f == n and c == n and not cl for _, n, f, c, cl in res)
        return ok, "；".join(f"{ds}：{f}/{n} 条记录 simulated=True 且来源为\"{tcommon.SIMULATED_LABEL}\"，公司名带模拟标记 {c}/{n}，"
                            f"与真实股票代码重合 {len(cl)}" for ds, n, f, c, cl in res)

    ctx = {"sample_spec": spec, "study": study(sample_id, ver), "materials": _materials(sample_id, ver),
           "prepare_lock": lambda sp: _prepare_spec(sp, lock=True), "can_monitor": lambda e: e["state"] in ("active", "paused"),
           "path_traversal": path_traversal, "simulated_labelled": simulated_labelled,
           "region_isolated": region_isolated, "cross_region_guarded": cross_region_guarded}
    return AC.redteam(ctx)


class RunIn(BaseModel):
    markets: list[str] | None = None
    loops: int = Field(5, ge=1, le=20)
    budget_usd: float = Field(2.0, gt=0, le=20)


@app.post("/api/research/{research_id}/versions/{version}/runs")
def start_runs(research_id: str, version: int, body: RunIn):
    """在所选市场分别运行同一个锁定版本（RS-09）；任务按顺序排队，由后台运行器执行。"""
    spec = get_version(research_id, version)
    markets = body.markets or [m for m in spec["markets"] if access.can(m)]
    for m in markets:
        access.require(m, t("在 {market} 市场发起运行", market=market_label(m)))
    if any(m not in spec["markets"] for m in markets):
        raise HTTPException(422, t("版本 v{version} 只包含市场 {markets}", version=version, markets=joinlist(spec["markets"])))
    kind = "text" if spec.get("signal_source") == "text" else None     # 文本信号研究（第 14.17 节）
    return store.create_jobs(research_id, version, markets, spec["horizon"], body.loops, body.budget_usd, kind)


def _job_markets(job: dict) -> list[str]:
    """Agent job 的 market 是 all；按 Agent 根研究的市场做地区过滤。"""
    if job.get("kind") == "agent":
        try:
            return agent_store.load(job["agent_id"])["root"]["markets"]
        except Exception:
            return []
    return [job.get("market")]


def _job_visible(job: dict) -> bool:
    return access.cross_region() or any(access.can(m) for m in _job_markets(job))


@app.get("/api/jobs")
def list_jobs(batch: str | None = None):
    return [_job_public(j) for j in store.list_jobs()
            if (batch is None or j["batch_id"] == batch) and _job_visible(j)]


JOB_ID = re.compile(r"^\d{14}_[0-9a-f]{4}_\d+_[a-z]{2,3}$")


def _load_job(job_id: str) -> dict:
    if not JOB_ID.match(job_id):
        raise HTTPException(404, t("任务不存在"))
    try:
        job = store.load_job(job_id)
    except FileNotFoundError:
        raise HTTPException(404, t("任务不存在"))
    if not _job_visible(job):
        access.deny(t("任务 {job_id}", job_id=job_id), job.get("market"))
    return job


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    """任务状态与 Factopia-Agent 控制台输出的最后 40 行（准备数据阶段尚无进度事件时显示）。"""
    job = _load_job(job_id)
    path = store.log_path(job_id)
    tail = path.read_text(errors="replace").splitlines()[-40:] if path.exists() else []
    return {**_job_public(job), "log_tail": tail, "exported": bool(job.get("run_id")) and (RESULTS / "runs" / job["run_id"] / "run.json").exists()}


@app.get("/api/jobs/{job_id}/live")
def job_live(job_id: str):
    """运行中的实时状态（运行器每 3 秒更新）：当前步骤、最近活动、各次回测结果。"""
    _load_job(job_id)
    return store.load_live(job_id) or {}


@app.post("/api/jobs/{job_id}/retry")
def retry_job(job_id: str):
    job = _load_job(job_id)
    if job["state"] not in ("failed", "cancelled", "budget_stopped"):
        raise HTTPException(409, t("只有失败或已停止的任务可以重新运行"))
    return store.retry_job(job)


class ResumeIn(BaseModel):
    budget_usd: float | None = Field(None, gt=0, le=20)


@app.get("/api/jobs/{job_id}/resume")
def job_resume_info(job_id: str):
    return store.resume_info(_load_job(job_id))


@app.post("/api/jobs/{job_id}/resume")
def resume_job(job_id: str, body: ResumeIn):
    """从断点继续：同一任务重新排队，Factopia-Agent 从最近的检查点续跑剩下的轮数（已完成的轮次与费用保留）。"""
    job = _load_job(job_id)
    access.require(job["market"], t("在该市场继续运行任务"))
    try:
        job = store.resume_job(job, body.budget_usd)
    except ValueError as e:
        raise HTTPException(409, str(e))
    if store.paused():                                    # 暂停原因已处理（如换了密钥）才会点续跑：一并恢复排队
        store.resume()
    return _job_public(job)


@app.get("/api/runner")
def runner_status():
    """后台运行器：是否暂停（及原因）、排队与运行中的任务数。"""
    jobs = store.list_jobs()
    return {"paused": store.paused(), "queued": sum(j["state"] == "queued" for j in jobs),
            "running": sum(j["state"] == "running" for j in jobs)}


@app.post("/api/runner/resume")
def runner_resume():
    """处理完暂停原因（如充值）后继续运行排队中的任务。"""
    store.resume()
    return runner_status()


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    job = _load_job(job_id)
    if job["state"] in store.FINAL_STATES:
        raise HTTPException(409, t("任务已结束"))
    store.request_cancel(job_id)
    return {"ok": True}


class AgentIn(BaseModel):
    research_id: str
    version: int
    rounds: int = Field(1, ge=1, le=20)
    markets: list[str] | None = None
    budget_usd: float | None = Field(None, gt=0, le=20)
    web_search: bool = False          # 仅勾选时才在诊断后检索外部资料
    deep_think: bool = False          # Planner → Critic → 修订 的多智能体规划


class AgentApproveIn(BaseModel):
    draft: dict | None = None
    run: bool = True
    by: str = "研究员（未登录）"


class AgentRejectIn(BaseModel):
    reason: str
    by: str = "研究员（未登录）"


class AgentStopIn(BaseModel):
    reason: str = "人工停止"
    by: str = "研究员（未登录）"


def _agent_visible(agent: dict) -> bool:
    markets = (agent.get("root") or {}).get("markets") or []
    return access.cross_region() or any(access.can(m) for m in markets)


def _agent_load(agent_id: str) -> dict:
    try:
        agent = agent_store.load(agent_id)
    except Exception:
        raise HTTPException(404, t("Agent 不存在"))
    if not _agent_visible(agent):
        access.deny(t("研究迭代 Agent {id}", id=agent_id))
    return agent


def _agent_job(agent_id: str) -> dict | None:
    jobs = [j for j in store.list_jobs() if j.get("kind") == "agent" and j.get("agent_id") == agent_id]
    return jobs[-1] if jobs else None


def _agent_rounds(agent: dict) -> list[dict]:
    out = []
    for n in range(1, int(agent.get("current_round") or 0) + 1):
        out.append({"n": n, **{name: agent_store.read_round(agent["agent_id"], n, name)
                               for name in ("facts", "diagnosis", "external", "plan", "draft_action", "next_version_draft",
                                            "approval", "action", "evaluation")}})
    return out


def _agent_trace(agent_id: str, limit: int = 200) -> list[dict]:
    path = agent_store.dir_path(agent_id) / "trace.jsonl"
    if not path.exists():
        return []
    items = []
    for line in path.read_text(encoding="utf-8").splitlines()[-limit:]:
        try:
            items.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return items


@app.get("/api/agents")
def list_agents():
    """研究迭代 Agent 列表（按根研究的市场做地区过滤）。"""
    out = []
    idea_titles = _idea_title_map()
    for agent in agent_store.list_agents():
        if not _agent_visible(agent):
            continue
        job = _agent_job(agent["agent_id"])
        root = agent.get("root") or {}
        rid, ver = root.get("research_id"), root.get("version")
        try:
            spec = store.load_version(rid, int(ver)) if rid and ver is not None else None
        except Exception:
            spec = None
        out.append({**agent, "job_state": job["state"] if job else None,
                    "research_title_zh": (spec or {}).get("title_zh"),
                    "hypothesis_zh": (spec or {}).get("hypothesis_zh"),
                    "idea_title": idea_titles.get(rid) if rid else None})
    return out


@app.post("/api/agents")
def create_agent(body: AgentIn):
    """从结果页启动研究迭代 Agent；只创建 agent 记录与 runner job，实际推进由 runner 执行。"""
    if not drafting.ID_PATTERN.match(body.research_id) or body.version not in store.versions(body.research_id):
        raise HTTPException(404, t("研究版本不存在"))
    spec = store.load_version(body.research_id, body.version)
    markets = body.markets or spec.get("markets") or []
    if not markets or any(m not in MARKETS for m in markets):
        raise HTTPException(422, t("市场必须是 {markets} 中的一个或多个", markets=", ".join(MARKETS)))
    for m in markets:
        access.require(m, t("研究 {rid} v{version}", rid=body.research_id, version=body.version))
    term = store.termination(body.research_id)
    if term:
        raise HTTPException(409, t("研究已人工终止（{by}，{at}）：不能再启动 Agent",
                                   by=term.get("by") or "—", at=term.get("at") or "—"))
    if body.web_search:
        from factopia.research import websearch
        if not websearch.configured():
            raise HTTPException(422, t("联网搜索未配置：在 .env 设置 FACTOPIA_SEARCH_API_KEY 后重启 api"))
    policy = agent_policy.load()
    if body.budget_usd is not None:
        policy["budget_usd"] = float(body.budget_usd)
    horizon = int(spec.get("horizon") or 20)
    agent = agent_store.create(body.research_id, body.version, policy, list(markets), horizon,
                               web_search=body.web_search, deep_think=body.deep_think)
    agent["round_limit"] = min(int(body.rounds), int(policy["max_rounds"]))
    agent_store.save(agent)
    job = store.create_agent_job(agent["agent_id"], body.research_id, body.version, list(markets),
                                 horizon, float(policy.get("budget_usd") or 2.0))
    return {"agent": agent, "job": _job_public(job)}


@app.get("/api/agents/{agent_id}")
def get_agent(agent_id: str):
    agent = _agent_load(agent_id)
    job = _agent_job(agent_id)
    children = []
    for cid in agent.get("child_jobs") or []:
        try:
            children.append(_job_public(store.load_job(cid)))
        except (FileNotFoundError, OSError):
            continue
    report_path = agent_store.dir_path(agent_id) / "report.md"
    root = agent.get("root") or {}
    rid, ver = root.get("research_id"), root.get("version")
    try:
        spec = store.load_version(rid, int(ver)) if rid and ver is not None else None
    except Exception:
        spec = None
    agent = {**agent, "research_title_zh": (spec or {}).get("title_zh"),
             "hypothesis_zh": (spec or {}).get("hypothesis_zh"),
             "idea_title": _idea_title_map().get(rid) if rid else None}
    return {"agent": agent, "rounds": _agent_rounds(agent), "children": children,
            "job": _job_public(job) if job else None,
            "report": report_path.read_text(encoding="utf-8") if report_path.exists() else None,
            "terminated": store.termination(root.get("research_id"))}


@app.get("/api/agents/{agent_id}/trace")
def get_agent_trace(agent_id: str, limit: int = Query(200, ge=1, le=1000)):
    _agent_load(agent_id)
    return {"items": _agent_trace(agent_id, limit)}


@app.get("/api/agents/{agent_id}/report")
def get_agent_report(agent_id: str):
    _agent_load(agent_id)
    path = agent_store.dir_path(agent_id) / "report.md"
    return {"markdown": path.read_text(encoding="utf-8") if path.exists() else ""}


@app.post("/api/agents/{agent_id}/approve")
def approve_agent(agent_id: str, body: AgentApproveIn):
    _agent_load(agent_id)
    try:
        out = agent_approve.approve(agent_id, draft=body.draft, run=body.run, by=body.by)
    except agent_approve.ApprovalError as e:
        raise HTTPException(409, str(e))
    except Exception as e:
        raise HTTPException(400, str(e))
    return {"agent": out["agent"], "saved": out["saved"],
            "job": _job_public(out["job"]) if out.get("job") else None}


@app.post("/api/agents/{agent_id}/reject")
def reject_agent(agent_id: str, body: AgentRejectIn):
    _agent_load(agent_id)
    try:
        out = agent_approve.reject(agent_id, body.reason, by=body.by)
    except agent_approve.ApprovalError as e:
        raise HTTPException(409, str(e))
    return {"agent": out["agent"], "job": _job_public(out["job"]) if out.get("job") else None}


@app.post("/api/agents/{agent_id}/stop")
def stop_agent(agent_id: str, body: AgentStopIn):
    _agent_load(agent_id)
    try:
        out = agent_approve.stop(agent_id, body.reason, by=body.by)
    except agent_approve.ApprovalError as e:
        raise HTTPException(409, str(e))
    return {"agent": out["agent"], "jobs": [_job_public(j) for j in out["jobs"]]}


@app.get("/api/agents/{agent_id}/overlap")
def agent_overlap(agent_id: str):
    """当前 Agent 版本与已获批 / 历史研究版本的打分相关性（冗余检查，BR-28）。"""
    agent = _agent_load(agent_id)
    from factopia.portfolio import combine
    from factopia.research import library
    rid = agent["root"]["research_id"]
    version = int(agent.get("current_version") or 0)
    current_key = f"{rid}.v{version}"
    approved = set()
    try:
        for x in library.approved():
            m = re.match(r"^(.+) v(\d+)$", str(x.get("group") or ""))
            if m:
                approved.add(f"{m.group(1)}.v{m.group(2)}")
    except Exception:
        pass
    out = {}
    for market in agent["root"]["markets"]:
        if not access.can(market):
            continue
        try:
            cands = combine.candidates(market, study)
        except Exception as e:
            out[market] = {"ok": False, "reason": f"无法读取候选信号：{e}"[:300]}
            continue
        if not any(c["key"] == current_key for c in cands):
            out[market] = {"ok": False, "reason": "当前版本在该市场没有采纳轮次或打分文件，无法比较"}
            continue
        try:
            res = combine.analyse(market, cands)
        except Exception as e:
            out[market] = {"ok": False, "reason": f"相关性计算失败：{e}"[:300]}
            continue
        if not res.get("ok"):
            out[market] = {"ok": False, "reason": res.get("reason") or "候选信号不足"}
            continue
        signals = {s["key"]: s for s in res.get("signals") or []}
        pairs = []
        for key, sig in signals.items():
            if key == current_key:
                continue
            corr = (res.get("score_corr") or {}).get(f"{current_key}|{key}")
            if corr is None:
                corr = (res.get("score_corr") or {}).get(f"{key}|{current_key}")
            ic = ((res.get("ic_corr") or {}).get(current_key) or {}).get(key)
            pairs.append({"key": key, "title": sig.get("title"), "kind": sig.get("kind"),
                          "approved": key in approved, "corr": corr, "ic_corr": ic,
                          "redundant": corr is not None and abs(corr) >= 0.7})
        pairs.sort(key=lambda x: -abs(x["corr"] or 0))
        out[market] = {"ok": True, "current": signals.get(current_key),
                       "pairs": pairs, "max_abs": abs(pairs[0]["corr"]) if pairs and pairs[0]["corr"] is not None else None,
                       "redundant": bool(pairs and pairs[0].get("redundant")),
                       "complement": res.get("verdict"),
                       "note": "打分相关性的绝对值为 0.7 及以上视为冗余；候选为各研究版本的采纳轮次，统计期为测试期"}
    return {"agent_id": agent_id, "research_id": rid, "version": version, "markets": out}


@app.get("/api/research/examples")
def research_examples():
    """研究规格示例（configs/research），供研究立项与审核页面预填。"""
    items = []
    for p in sorted((CONFIGS / "research").glob("*.yaml")):
        items.append(yaml.safe_load(p.read_text(encoding="utf-8")))
    return items


@app.get("/api/context/{market}")
def market_context(market: str, lang: str = Query("zh", pattern="^(zh|en)$")):
    """团队审核过的市场介绍（configs/rdagent/context）。"""
    if market not in MARKETS:
        raise HTTPException(404, t("市场不存在"))
    access.require(market, t("{market} 市场介绍", market=market_label(market)))
    path = CONFIGS / "rdagent" / "context" / f"{market}.{lang}.md"
    return {"market": market, "lang": lang, "markdown": path.read_text(encoding="utf-8")}


# ---------------------------------------------------------------- 情报台：多语言公告与文本信号（Spec 第 11 章）
from factopia.text import common as tcommon            # noqa: E402
from factopia.text import review as treview            # noqa: E402
from factopia.text import search as tsearch            # noqa: E402


def _text_ds(dataset: str) -> Path:
    if dataset not in tcommon.DATASETS:
        raise HTTPException(404, t("数据集不存在：{dataset}", dataset=dataset))
    access.require(tcommon.DATASETS[dataset]["market"], t("公告数据集 {dataset}", dataset=dataset))
    return tcommon.ds_dir(dataset)


def _text_allowed() -> list[str]:
    """地区视角：当前角色可见的公告数据集。"""
    return [ds for ds, cfg in tcommon.DATASETS.items() if access.can(cfg["market"])]


@app.get("/api/text/overview")
def text_overview():
    """各数据集（法国真实 / 香港、英国模拟）的规模、来源、许可、检验结果与三市场对比。"""
    out = []
    for ds, cfg in tcommon.DATASETS.items():
        if not access.can(cfg["market"]):                      # 地区视角
            continue
        d = tcommon.ds_dir(ds)
        s = tcommon.read_json(d / "summary.json") or {}
        out.append({"dataset": ds, "market": cfg["market"], "market_zh": MARKET_ZH[cfg["market"]],
                    "simulated": cfg["simulated"], "source": t(cfg["source"]), "licence": t(cfg["licence"]),
                    "processing_delay_min": cfg["processing_delay_min"], "ready": bool(s),
                    "n_filings": s.get("n_filings", 0), "n_companies": s.get("n_companies", 0),
                    "n_changes": s.get("n_changes", 0), "hold_days": s.get("hold_days"),
                    "evaluation": s.get("evaluation"), "truth": tcommon.read_json(d / "truth.json"),
                    "sensitivity": tcommon.read_json(d / "sensitivity.json")})
    g = tcommon.glossary()
    concepts = [{"concept": c, "zh": v["zh_name"], "en": v["en_name"], "fr": v["fr_name"], "terms": v["terms"]}
                for c, v in g["concepts"].items()]
    cmp = tcommon.read_json(tcommon.TEXT / "compare.json")
    if cmp and not access.cross_region():
        cmp = {**cmp, "markets": [r for r in cmp["markets"] if access.can(r["market"])]}
    counts = {"pending": 0, "done": 0, "pending_real": 0, "pending_simulated": 0, "must_real": 0}
    for ds in _text_allowed():
        c = treview.queue(ds, limit=0)["counts"]
        counts["pending"] += c["pending"]
        counts["done"] += c["done"]
        counts["pending_simulated" if tcommon.DATASETS[ds]["simulated"] else "pending_real"] += c["pending"]
        if not tcommon.DATASETS[ds]["simulated"]:     # 只有真实数据"必须复核"组的待复核阻止提交审批
            counts["must_real"] += c["tiers"]["must"]["pending"]
    pl = tcommon.pipeline()
    return {"datasets": out, "compare": cmp, "glossary_version": g["version"], "concepts": concepts, "review_counts": counts,
            "pipeline": {"screening": pl["screening"], "review": pl["review"]}, "glossary_additions": g.get("additions", [])}


@app.get("/api/text/{dataset}/filings")
def text_filings(dataset: str, instrument: str | None = None, limit: int = Query(200, le=2000)):
    s = tcommon.read_json(_text_ds(dataset) / "summary.json")
    if not s:
        raise HTTPException(404, t("该数据集尚未生成文本信号（先运行 python -m factopia.text all）"))
    items = [f for f in s["filings"] if not instrument or f["instrument"] == instrument]
    exc = [f for f in s.get("excluded") or [] if not instrument or f["instrument"] == instrument]
    return {"dataset": dataset, "simulated": s["simulated"], "source": t(s["source"]), "licence": t(s["licence"]),
            "total": len(items), "items": items[:limit], "excluded": exc, "cleaning": s.get("cleaning")}


@app.get("/api/text/{dataset}/filings/{doc_id}")
def text_filing(dataset: str, doc_id: str):
    """一篇公告：原文段落（不改动）+ 各段的概念标签、译文、置信度、复核状态。"""
    d = _text_ds(dataset)
    if not re.fullmatch(r"[A-Za-z0-9_\-]{3,80}", doc_id):
        raise HTTPException(404, t("公告不存在"))
    doc = tcommon.read_json(d / "docs" / f"{doc_id}.json")
    if not doc:
        raise HTTPException(404, t("公告不存在"))
    lab = tcommon.read_json(d / "labels" / f"{doc_id}.json") or {"labels": []}
    s = tcommon.read_json(d / "summary.json") or {"filings": []}
    meta = next((f for f in s["filings"] if f["id"] == doc_id), None)
    dec = treview.decisions()
    names = tcommon.concept_names()
    by_i = {x["i"]: treview.apply(x, dec.get(treview.key(dataset, doc_id, x["i"]))) for x in lab["labels"]}
    paras = []
    for p in doc["paragraphs"]:
        x = by_i.get(p["i"])
        paras.append({"i": p["i"], "text": p["text"],
                      "concepts": [{**c, "name": names.get(c["concept"], c["concept"])} for c in x["concepts"]] if x else [],
                      "translation": (x or {}).get("translation") or {}, "translation_confidence": (x or {}).get("translation_confidence"),
                      "flags": [{"code": f, "label": treview.FLAG_ZH.get(f, f)} for f in (x or {}).get("flags", [])],
                      "review_status": (x or {}).get("review_status"), "method": (x or {}).get("method")})
    return {"dataset": dataset, "simulated": tcommon.DATASETS[dataset]["simulated"], "meta": meta,
            "model": lab.get("model"), "prompt_version": lab.get("prompt_version"),
            "glossary_version": lab.get("glossary_version"), "labelled_at": lab.get("labelled_at"),
            "pages_total": doc.get("pages_total"), "pages_read": doc.get("pages_read"), "paragraphs": paras}


@app.get("/api/text/search")
def text_search(q: str = "", dataset: list[str] | None = Query(None), concept: list[str] | None = Query(None),
                limit: int = Query(50, le=200)):
    for ds in dataset or []:
        _text_ds(ds)
    return tsearch.search(q, dataset or _text_allowed(), concept, limit)


@app.get("/api/text/review")
def text_review_queue(status: str = Query("pending", pattern="^(pending|done|all)$"), dataset: str | None = None,
                      limit: int = Query(100, le=500), tier: str = Query("all", pattern="^(all|must|sample|impact|other)$")):
    if dataset:
        _text_ds(dataset)
        return treview.queue(dataset, status, limit, tier)
    res = [treview.queue(ds, status, limit, tier) for ds in _text_allowed()]   # 地区视角：只看本地区数据集的复核队列
    order = {t: n for n, t in enumerate(treview.TIERS)}
    return {"items": sorted([x for r in res for x in r["items"]], key=lambda it: order[it["tier"]])[:limit], "actions": treview.ACTIONS,
            "tiers_zh": treview.TIERS,
            "counts": {"pending": sum(r["counts"]["pending"] for r in res), "done": sum(r["counts"]["done"] for r in res),
                       "tiers": {t: {k: sum(r["counts"]["tiers"][t][k] for r in res) for k in ("pending", "done")} for t in treview.TIERS}}}


@app.get("/api/text/review/accuracy")
def text_review_accuracy():
    """抽样质检：大模型判断的准确率与术语表漏检率（真实数据集）。"""
    return {"datasets": [treview.accuracy(ds) for ds in _text_allowed() if not tcommon.DATASETS[ds]["simulated"]]}


@app.get("/api/text/glossary/candidates")
def text_glossary_candidates():
    """术语表扩充：AI 找到的候选术语、已批准的新增术语、生成记录。"""
    from factopia.text import glossary_suggest
    return glossary_suggest.candidates()


class GlossaryDecisionIn(BaseModel):
    action: str = Field(pattern="^(approve|reject)$")
    by: str = Field(max_length=60)
    note: str = Field("", max_length=300)
    term: str | None = Field(None, max_length=80)


@app.post("/api/text/glossary/candidates/{cid}")
def text_glossary_decide(cid: str, body: GlossaryDecisionIn):
    from factopia.text import glossary_suggest
    try:
        return glossary_suggest.decide(cid, body.action, body.by, body.note, body.term)
    except KeyError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))


class SummaryIn(BaseModel):
    q: str = Field(min_length=1, max_length=300)
    dataset: list[str] | None = None
    concept: list[str] | None = None


@app.post("/api/text/summary")
def text_summary(body: SummaryIn):
    """对检索结果做 AI 摘要；每句结论带引用编号，无引用的句子被丢弃（BR-10）。"""
    for ds in body.dataset or []:
        _text_ds(ds)
    hits = tsearch.search(body.q, body.dataset or _text_allowed(), body.concept, 12)["results"]
    try:
        return tsearch.summarize(body.q, hits)
    except drafting.DraftError as e:
        raise HTTPException(503, str(e))


class DigCreateIn(BaseModel):
    dataset: str
    instrument: str = Field(min_length=1, max_length=40)
    company: str = Field("", max_length=200)
    filing_id: str | None = None
    web_search: bool = False


@app.post("/api/text/dig")
def text_dig_create(body: DigCreateIn):
    """公告深挖（WF-04）：为公司启动有界检索-提取-决策循环，产出风险画像或数据不足结论。"""
    _text_ds(body.dataset)                          # 数据集与地区权限
    from factopia.agents import dig, policy as policy_mod
    try:
        filing = None
        if body.filing_id:
            s = tcommon.read_json(tcommon.ds_dir(body.dataset) / "summary.json") or {}
            meta = next((f for f in s.get("filings") or [] if f["id"] == body.filing_id), None)
            if not meta:
                raise HTTPException(404, t("公告不存在"))
            filing = {"id": meta["id"], "title": meta["title"], "published_at": meta["published_at"],
                      "tone_total": meta.get("tone_total"), "change": meta.get("change"),
                      "concepts": [c for c, v in (meta.get("changes") or {}).items() if v is not None]}
        rec = dig.create(body.dataset, body.company, body.instrument, filing, policy_mod.load_dig(),
                         web_search=body.web_search)
        job = store.create_dig_job(rec["dig_id"], rec["instrument"], float(rec["policy"]["budget_usd"]))
        rec["job_id"] = job["job_id"]
        dig.save(rec)
    except dig.DigError as e:
        raise HTTPException(409 if "已有" in str(e) else 422, str(e))
    except policy_mod.PolicyError as e:
        raise HTTPException(422, str(e))
    return {"dig_id": rec["dig_id"], "job_id": job["job_id"], "state": rec["state"],
            "created_at": rec["created_at"]}


@app.get("/api/text/digs")
def text_digs(dataset: str = Query(...), instrument: str = Query(..., min_length=1, max_length=40)):
    """该公司最近一次公告深挖的状态、轮次与结论（前端 5 秒轮询）。"""
    _text_ds(dataset)
    from factopia.agents import dig
    rec = dig.latest(dataset, instrument)
    if not rec:
        raise HTTPException(404, t("该公司还没有公告深挖记录"))
    rounds = []
    for n in range(1, int(rec.get("round") or 0) + 1):
        rounds.append({"round": n, **{name: dig.read_round(rec["dig_id"], n, name)
                                      for name in ("plan", "rewrite", "search", "annotate", "summarize",
                                                   "extract", "conclusion")}})
    return {"dig": rec, "rounds": rounds}


class ReviewIn(BaseModel):
    dataset: str
    doc_id: str
    i: int
    action: str
    reviewer: str
    note: str = ""
    concepts: list[dict] | None = None
    translation: dict | None = None


@app.post("/api/text/review")
def text_review_decide(body: ReviewIn):
    _text_ds(body.dataset)
    try:
        return treview.decide(body.dataset, body.doc_id, body.i, body.action, body.reviewer, body.note,
                              body.concepts, body.translation)
    except KeyError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))


# ---------------------------------------------------------------- 数据台：证券主数据、公司行动、口径与规则、时间点一致性（Spec 第 14.10 节）
REFDATA = Path(os.environ.get("FACTOPIA_RUNTIME", "/workspace/runtime")) / "refdata"


def _records(df: pd.DataFrame) -> list[dict]:
    return json.loads(df.to_json(orient="records", force_ascii=False))


def _ref_parquet(name: str) -> pd.DataFrame:
    p = REFDATA / f"{name}.parquet"
    if not p.exists():
        raise HTTPException(404, t("参考数据尚未生成（先运行 python -m factopia.refdata all）"))
    return pd.read_parquet(p)


@app.get("/api/pit")
def pit_status():
    """各数据域的时间点一致性状态；所有结果页面据此标注（BR-18）。"""
    return _json(RESULTS / "pit_status.json")


@app.get("/api/refdata/summary")
def refdata_summary():
    def rd(name):
        p = REFDATA / name
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    pit = RESULTS / "pit_status.json"
    vi = REFDATA / "vendor_imports.jsonl"         # 数据商导入记录（第 14.21 节）
    return {"master": rd("master_summary.json"), "actions": rd("actions_summary.json"),
            "pit": json.loads(pit.read_text(encoding="utf-8")) if pit.exists() else None,
            "vendor_imports": [json.loads(x) for x in vi.read_text(encoding="utf-8").splitlines() if x.strip()] if vi.exists() else [],
            "vendor_templates": "configs/refdata/vendor_templates/README.md"}


@app.get("/api/refdata/securities")
def refdata_securities(market: str | None = Query(None, pattern="^(hk|uk|fr)$")):
    sec = _ref_parquet("securities")
    rel = _ref_parquet("relations")
    if market:
        access.require(market, t("{market} 市场的证券主数据", market=market_label(market)))
        sec = sec[sec["market"] == market]
    sec = sec[sec["market"].isin(access.markets())]           # 地区视角
    multi = sec.groupby("issuer_id")["market"].nunique()
    sec = sec.assign(multi_market=sec["issuer_id"].map(multi).fillna(1) > 1)
    rel = rel[rel["issuer_id"].isin(sec["issuer_id"])]
    return {"securities": _records(sec), "relations": _records(rel)}


@app.get("/api/refdata/actions")
def refdata_actions(symbol: str | None = None, type: str | None = None, limit: int = Query(500, le=5000)):
    df = _ref_parquet("corporate_actions")
    if "market" in df.columns:
        df = df[df["market"].isin(access.markets())]           # 地区视角
    if symbol:
        df = df[df["symbol"] == symbol]
    if type:
        df = df[df["type"] == type]
    counts = df["type"].value_counts().to_dict()
    return {"total": len(df), "counts": counts, "items": _records(df.sort_values("date", ascending=False).head(limit))}


@app.get("/api/refdata/dictionary")
def refdata_dictionary():
    f = yaml.safe_load((CONFIGS / "refdata" / "fields.yaml").read_text(encoding="utf-8"))
    m = yaml.safe_load((CONFIGS / "refdata" / "markets.yaml").read_text(encoding="utf-8"))
    mem = {}
    for mk in MARKETS:
        p = CONFIGS / "universe" / "membership" / f"{mk}.csv"
        if p.exists():
            d = pd.read_csv(p, dtype=str).fillna("")
            mem[mk] = {"rows": len(d), "sources": d["source"].value_counts().to_dict(),
                       "point_in_time": bool(len(d)) and not (d["source"] == "current_list").any()}
    from factopia.text.common import DATASETS as TDS
    text_delay = {mk: TDS[ds]["processing_delay_min"] for mk, ds in srcs.TEXT_DATASETS.items() if ds in TDS}
    return {"fields": f, "markets": m, "membership": mem, "text_delay_min": text_delay}
