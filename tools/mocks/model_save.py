# -*- coding: utf-8 -*-
# tools/mocks/model_save.py — MOCK:模型保存(model_save),口径见 AGENT/modeling_agent.md
# 上游正式建模评估(model_train_eval)success 后,落占位模型文件 runs/{run_id}/models/{run_id}_model.txt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tools/ 入 path,供 common.artifact 导入

from common import paths
from common.artifact import cli_main, read_latest

TOOL = "tools/mocks/model_save.py"


def model_save(cfg, run_id):
    """MOCK 模型保存:占位文本模型,登记 chosen_params 与上游评估摘要"""
    env = read_latest(run_id, "model_train_eval")
    path = paths.model_path(run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("MOCK LightGBM model\n"
                    f"run_id={run_id}\n"
                    "chosen_params=" + json.dumps(env["results"]["chosen_params"], ensure_ascii=False) + "\n",
                    encoding="utf-8")
    results = {"model_path": str(path)}
    return results, {"model_path": str(path)}


if __name__ == "__main__":
    cli_main("model_save", TOOL, model_save)