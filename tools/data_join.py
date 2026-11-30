# -*- coding: utf-8 -*-
# tools/data_join.py — 宽表连接(data_join),口径见 AGENT/preprocess_agent.md「步骤详细口径」
# 读拼表前清洗(pre_join_clean)后的 cache 文件(X 逐文件含 file_key),清洗摘要随本步信封落库
# join key 仅取角色确认卡标记 X join X / Y join X 的列(config x_join_x_keys/y_join_x_keys,复合键支持):
#   X join X:各 data_X 之间按该键相互 inner join;Y join X:data_Y 为基表按该键连接 X 宽表
# --precheck 快速预检(先于正式连接):各 data_X 间 x_join_x 键两两匹配率,任一 <100% → phase=precheck_pending 转用户裁决
import json
from pathlib import Path

import numpy as np
import pandas as pd

from common.artifact import cli_main, BusinessError, InvalidDataError, read_latest
from common.io_utils import load_table, validate_month, validate_target

STEP = "data_join"
TOOL = "tools/data_join.py"
KEY_ROLES = ("test_id", "id_number", "mobile", "ds")  # 可标连接键的角色,其余角色作键 → 报错


def _load_cache(run_id, name):
    """读 cache 文件,缺失 → 业务失败,hint 提示先执行拼表前清洗(pre_join_clean)"""
    path = Path("cache") / f"{run_id}_{name}"
    if not path.exists():
        raise BusinessError(message=f"清洗产物缺失: {path}",
                            hint="先执行拼表前清洗(pre_join_clean)后再重跑宽表连接(data_join)")
    return path


def _validate_keys(df, keys, name):
    """连接键校验:列存在、无缺失、无重复(任一侧重复即重复匹配风险)→ invalid_data"""
    missing = [k for k in keys if k not in df.columns]
    if missing:
        raise InvalidDataError(message=f"{name} 缺少连接键列: {missing}",
                               hint="检查 config 的 x_join_x_keys/y_join_x_keys 与输入文件实际列名")
    null_mask = df[keys].isna().any(axis=1)
    if null_mask.any():
        raise InvalidDataError(message=f"{name} 连接键存在缺失值,共 {int(null_mask.sum())} 行",
                               hint="补齐或剔除连接键缺失的样本后重跑拼表前清洗(pre_join_clean)与宽表连接(data_join)")
    dup_mask = df.duplicated(subset=keys)
    if dup_mask.any():
        examples = df.loc[dup_mask, keys].drop_duplicates().head(5).to_dict(orient="records")
        raise InvalidDataError(message=f"{name} 连接键存在重复(重复匹配),示例: {examples}",
                               hint="去重或修正连接键后重跑拼表前清洗(pre_join_clean)与宽表连接(data_join)")


def _counts(series):
    """取值计数,键统一转 str 保证 JSON 合法;缺失计入 null 键"""
    vc = series.value_counts(dropna=False)
    return {("null" if pd.isna(k) else str(k)): int(v) for k, v in vc.items()}


def _x_frames(cfg, run_id):
    """逐 data_X 读清洗后 cache:(file_key, DataFrame) 列表"""
    dx = cfg["data"]["data_x"]
    xs = [dx] if isinstance(dx, str) else dx
    return [(Path(p).stem, load_table(_load_cache(run_id, f"x_clean_{Path(p).stem}.parquet")))
            for p in xs]


def _check_key_roles(run_id, keys):
    """连接键角色校验:键须在角色确认表且角色为 test_id/id_number/mobile/ds,
    target/month/feature/exclude 作键 → invalid_data(报错含列名与角色)"""
    rows = read_latest(run_id, "column_role_infer")["results"]["column_roles"]
    for c in keys:
        hits = [r for r in rows if r["new_name"] == c]
        if not hits:
            raise InvalidDataError(message=f"连接键 {c} 不在角色确认表中",
                                   hint="回角色确认卡(column_role_infer)标记连接键并重新确认")
        bad = [r for r in hits if r["role"] not in KEY_ROLES]
        if bad:
            detail = ", ".join(f"{r['file_key']}.{r['column']} 角色={r['role']}" for r in bad)
            raise InvalidDataError(message=f"连接键 {c} 存在禁止作键的角色: {detail}",
                                   hint=f"仅 {'/'.join(KEY_ROLES)} 角色可标连接键,回角色确认卡改标后重跑")


def _precheck(cfg, run_id):
    """快速预检:各 data_X 间 x_join_x 键两两匹配率(匹配率=交集键数/较小侧键数);
    无 x_join_x 键或仅 1 个 data_X → 跳过;任一 <100% → precheck_pending,Agent 提示用户裁决不进正式连接"""
    x_keys = cfg["data"]["x_join_x_keys"]
    x_frames = _x_frames(cfg, run_id)
    if not x_keys or len(x_frames) < 2:
        return ({"phase": "precheck_skipped", "pairs": [], "all_matched": True},
                {"n_pairs": 0, "min_rate": None})
    _check_key_roles(run_id, x_keys)
    for k, xf in x_frames:
        _validate_keys(xf, x_keys, f"data_X({k})")
    ks = {k: set(map(tuple, xf[x_keys].itertuples(index=False, name=None))) for k, xf in x_frames}
    pairs = []
    for i in range(len(x_frames)):
        for j in range(i + 1, len(x_frames)):
            a, b = x_frames[i][0], x_frames[j][0]
            inter = len(ks[a] & ks[b])
            small = min(len(ks[a]), len(ks[b]))
            pairs.append({"a": a, "b": b, "n_a": len(ks[a]), "n_b": len(ks[b]),
                          "n_matched": inter, "match_rate": round(inter / small, 6) if small else 0.0})
    all_matched = all(p["match_rate"] == 1.0 for p in pairs)
    results = {"phase": "precheck_pending" if not all_matched else "precheck_passed",
               "pairs": pairs, "all_matched": all_matched}
    summary = {"n_pairs": len(pairs), "min_rate": min(p["match_rate"] for p in pairs)}
    return results, summary


def join(cfg, run_id, precheck=False):
    """precheck=True 走快速预检;否则正式连接:各 data_X 按 x_join_x 键相互 inner join,
    再以 data_Y 为基表按 y_join_x 键 inner join,产出 data/{run_id}_joined.parquet。
    含数据体检:行数、匹配明细、target 分布、各 split 样本量、各月样本量、坏率。
    连接键缺失/重复匹配/非法角色作键、跨文件非连接键同名列 → invalid_data(退出码 4);
    匹配率<100% → 落库行数差与未匹配行数,确认交互由 Agent 层处理(决策点)。
    返回 (results, summary)"""
    if precheck:
        return _precheck(cfg, run_id)
    d = cfg["data"]
    x_keys, y_keys, target = d["x_join_x_keys"], d["y_join_x_keys"], d["target_col"]
    month_col, split_point = d["month_col"], d["split_col"]
    if not y_keys:
        raise BusinessError(message="缺少 Y join X 连接键(y_join_x_keys 为空)",
                            hint="回角色确认卡(column_role_infer)标记 Y join X 并重新确认",
                            code="missing_param")
    x_frames = _x_frames(cfg, run_id)
    y_key = Path(d["data_y"]).stem
    y = load_table(_load_cache(run_id, "y_clean.parquet"))
    clean_summary = json.loads(_load_cache(run_id, "clean_summary.json").read_text(encoding="utf-8"))

    _check_key_roles(run_id, sorted(set(x_keys + y_keys)))
    if len(x_frames) >= 2 and not x_keys:
        raise InvalidDataError(message="多个 data_X 须标记 X join X 连接键",
                               hint="回角色确认卡(column_role_infer)标记 X join X 并重新确认")
    for k, xf in x_frames:
        if x_keys:
            _validate_keys(xf, x_keys, f"data_X({k})")
        if set(y_keys) <= set(xf.columns):
            _validate_keys(xf, y_keys, f"data_X({k})")
    _validate_keys(y, y_keys, "data_Y")
    x_union = set().union(*(set(xf.columns) for _, xf in x_frames))
    miss = [c for c in y_keys if c not in x_union]
    if miss:
        raise InvalidDataError(message=f"Y join X 键在 data_X 侧缺少: {miss}",
                               hint="检查连接键标记与 column_mapping 后重跑拼表前清洗(pre_join_clean)与宽表连接(data_join)")
    # 跨文件非连接键同名列冲突 → invalid_data(后缀可经 column_mapping 持久化)
    all_keys = set(x_keys + y_keys)
    seen = {}
    for k, df in x_frames + [(y_key, y)]:
        for c in df.columns:
            if c in all_keys:
                continue
            if c in seen and seen[c] != k:
                raise InvalidDataError(message=f"跨文件非连接键同名列: {c}({seen[c]} 与 {k})",
                                       hint="重命名或剔除同名列(后缀并入 column_mapping)后重跑拼表前清洗(pre_join_clean)与宽表连接(data_join)")
            seen[c] = k
    validate_target(y, target)
    validate_month(y, month_col)

    # X join X:各 data_X 按 x_join_x 键相互 inner join(复合键 on=列表)
    xbase = x_frames[0][1]
    for k, xf in x_frames[1:]:
        xbase = xbase.merge(xf, on=x_keys, how="inner", validate="one_to_one")
    # Y join X:data_Y 基表按 y_join_x 键连接 X 宽表
    n_before = len(y)
    merged = y.merge(xbase, on=y_keys, how="inner", validate="one_to_one")
    joins = [{"file_key": "+".join(k for k, _ in x_frames), "n_x": len(xbase),
              "n_unmatched": len(xbase) - len(merged),
              "match_rate": round(len(merged) / len(xbase), 6) if len(xbase) else None,
              "n_base_before": n_before, "n_base_after": len(merged)}]

    # 派生划分:month <= 切分点 → base_data,否则 test_data(inner join 保证月份无缺失)
    month_num = pd.to_numeric(merged[month_col])
    merged["split"] = np.where(month_num <= split_point, "base_data", "test_data")

    out = Path("data") / f"{run_id}_joined.parquet"
    out.parent.mkdir(parents=True, exist_ok=True)
    merged.to_parquet(out, index=False)

    results = {
        "phase": "joined",
        "out": str(out),
        "n_rows": len(merged),
        "n_y": len(y),
        "join_keys": {"x_join_x": x_keys, "y_join_x": y_keys},
        "joins": joins,
        "target_distribution": _counts(merged[target]),
        "split_counts": _counts(merged["split"]),
        "month_counts": _counts(merged[month_col]),
        "bad_rate": round(float(merged[target].mean()), 6),
        "clean_summary": clean_summary,
    }
    summary = {"n_rows": len(merged), "match_rates": {j["file_key"]: j["match_rate"] for j in joins}}
    return results, summary


if __name__ == "__main__":
    cli_main(STEP, TOOL, join,
             param_keys=["data.x_join_x_keys", "data.y_join_x_keys", "data.target_col",
                         "data.split_col", "data.month_col"],
             switch_args=["precheck"])