# -*- coding: utf-8 -*-
# tools/mocks/gen_synth_data.py — 合成数据生成器(仅供 mock 闭环与 L2 测试,不入 WORKFLOW)
# 默认 1000 行、seed 42、6 个月(202510-202603),split_col=202601 可切 base_data/test_data
# 产出:X 两 csv + Y csv + 指标字典 csv;关联键 cust_no,标签 label,月份 month
# 特殊值注入与 default_config clean_presets 对应:f0 列 -999/-1111,score 列 0
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

MONTHS = [202510, 202511, 202512, 202601, 202602, 202603]
F0 = [f"f0_{i:02d}" for i in range(1, 5)]
SCORE = [f"score_{i:02d}" for i in range(1, 5)]
NOISE = [f"noise_{i:02d}" for i in range(1, 5)]


def generate(out_dir="data", n=1000, seed=42):
    """生成合成数据四文件,返回 {data_x:[路径,路径], data_y:路径, dict_file:路径}"""
    rng = np.random.default_rng(seed)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    cust_no = [f"C{i:05d}" for i in range(1, n + 1)]
    month = rng.choice(MONTHS, size=n)
    f0 = rng.normal(0, 1, size=(n, 4)).round(4)
    score = rng.uniform(300, 900, size=(n, 4)).round(1)
    noise = rng.normal(0, 1, size=(n, 4)).round(4)
    for j in range(4):
        mask = rng.random(n) < 0.02
        f0[mask, j] = rng.choice([-999, -1111], size=int(mask.sum()))
        smask = rng.random(n) < 0.02
        score[smask, j] = 0
    label = rng.binomial(1, np.where(f0[:, 0] > 0, 0.3, 0.1))
    x1 = pd.DataFrame({"cust_no": cust_no,
                       **{c: f0[:, j] for j, c in enumerate(F0)},
                       SCORE[0]: score[:, 0], SCORE[1]: score[:, 1]})
    x2 = pd.DataFrame({"cust_no": cust_no, SCORE[2]: score[:, 2], SCORE[3]: score[:, 3],
                       **{c: noise[:, j] for j, c in enumerate(NOISE)}})
    y = pd.DataFrame({"cust_no": cust_no, "label": label, "month": month})
    dict_df = pd.DataFrame({"name": F0 + SCORE + NOISE,
                            "desc": [f"合成指标{c}" for c in F0 + SCORE + NOISE]})
    paths = {"data_x": [str(out / "synth_X1.csv"), str(out / "synth_X2.csv")],
             "data_y": str(out / "synth_Y.csv"), "dict_file": str(out / "synth_dict.csv")}
    x1.to_csv(paths["data_x"][0], index=False)
    x2.to_csv(paths["data_x"][1], index=False)
    y.to_csv(paths["data_y"], index=False)
    dict_df.to_csv(paths["dict_file"], index=False)
    return paths


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", default="data")
    parser.add_argument("--rows", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    print(json.dumps(generate(args.out_dir, args.rows, args.seed), ensure_ascii=False))