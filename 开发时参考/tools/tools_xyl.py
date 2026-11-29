#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
@Time: 2025/11/10 17:45
@Author: XYL
@Description: 定制评分开发工具包
"""
from math import log
import numpy as np
import pprint
import pandas as pd
import lightgbm as lgb
from sklearn.model_selection import train_test_split
from sklearn import metrics
from sklearn.metrics import roc_curve, auc, roc_auc_score, make_scorer
from sklearn.model_selection import GridSearchCV, cross_val_score, StratifiedKFold, ParameterGrid, cross_validate
# 可选导入：贝叶斯调参相关库
try:
    from hyperopt import fmin, tpe, hp, partial, STATUS_OK, STATUS_FAIL, Trials
    from hyperopt.pyll.stochastic import sample
except ImportError:
    print("Warning: hyperopt library not installed. Bayesian optimization functions will not be available.")
# 可选导入：toad库
try:
    import toad
except ImportError:
    print("Warning: toad library not installed. Some functions may not be available.")
import datetime
import time
from IPython.core.interactiveshell import InteractiveShell
from openpyxl.styles import Alignment, Font
import os
from tqdm import tqdm
import scorecardpy as sc
import gc
from pathlib import Path
import pprint
import matplotlib.pyplot as plt

# 定义样式
center_align = Alignment(horizontal="center", vertical="center")
bold_font = Font(bold=True)


def format_sheet(ws):
    max_row = ws.max_row
    max_col = ws.max_column
    # 1. 设置所有单元格居中
    for row in ws.iter_rows(min_row=1, max_row=max_row, min_col=1, max_col=max_col):
        for cell in row:
            cell.alignment = center_align
    # 2. 表头第一行加粗
    for cell in ws[1]:
        cell.font = bold_font
    # 3. 自适应列宽
    for col in ws.columns:
        max_length = 0
        column = col[0].column_letter
        for cell in col:
            if cell.value:
                cell_len = len(str(cell.value))
                if cell_len > max_length:
                    max_length = cell_len
        # 加宽系数，防止文字紧贴边框
        adjusted_width = max_length + 2
        ws.column_dimensions[column].width = adjusted_width
        
def copy_all_sheets(source_file: str, writer, sheet_prefix: str = "") -> int:
    """
    将源Excel所有sheet复制写入目标ExcelWriter
    :param source_file: 源Excel路径
    :param writer: pd.ExcelWriter对象（目标文件）
    :param sheet_prefix: sheet名称前缀，避免重名
    :return: 复制sheet数量
    """
    xl_file = pd.ExcelFile(source_file)
    sheet_names = xl_file.sheet_names
    for sheet in sheet_names:
        df = pd.read_excel(source_file, sheet_name=sheet)
        new_sheet = f"{sheet_prefix}{sheet}"
        df.to_excel(writer, sheet_name=new_sheet, index=False)
        print(f"  └─ 写入sheet：{new_sheet} | {len(df)}行")


def time_cost(start_time):
    total = time.time() - start_time
    print(f"\n{'='*40} 计时模块 {'='*40}")
    print(f"总耗时: {total/3600:.1f} h / {total/60:.1f} min / {total:.1f} s")  
    

def format_output(input_text, width=40, indent=2, max_len=10):
    """
    格式化输出文本，字典的值长度超过 max_len 时自动截断显示。
    
    参数:
        input_text: 要输出的内容（列表、字典等）
        width: 每行最大宽度
        indent: 缩进空格数
        max_len: 值的最大显示长度，超过时截断
    """
    def truncate_value(v):
        if isinstance(v, (list, tuple)) and len(v) > max_len:
            half = max_len // 2
            return v[:half] + [f'....中间省略{len(v)-max_len}项....'] + v[-half:]
        return v

    if isinstance(input_text, dict):
        truncated = {k: truncate_value(v) for k, v in input_text.items()}
        pprint.pprint(truncated, width=width, indent=indent)
    else:
        pprint.pprint(input_text, width=width, indent=indent)
    
def special_values(df, special_rules, inplace=False):
    """
    按配置规则替换 DataFrame 中的特殊值为 np.nan（向量化实现，适合大数据量）。

    参数:
        df: pd.DataFrame, 需要处理的数据（通常几千列、几十万~几百万行）
        special_rules: dict, 配置规则，格式如下：
            {
                [-999, -1111]: ['col1', 'col3', 'col5'],   # 这些列同时处理 -999 和 -1111
                [0]: ['col2', 'col4', 'col6'],              # 这些列处理 0
            }
            键：特殊值列表（可单值或多值），值：列名列表
        inplace: bool, 是否原地修改，默认 False（返回新 DataFrame）

    返回:
        pd.DataFrame, 处理后的数据
        float, 处理耗时（秒）
    """
    start_time = time.time()
    if not inplace:
        df = df.copy()
    processed_cols = set()
    for special_vals, cols in special_rules.items():
        if not isinstance(special_vals, (list, tuple)):
            special_vals = [special_vals]
        if not isinstance(cols, (list, tuple)):
            cols = [cols]
        cols = [c for c in cols if c in df.columns]
        if not cols:
            print(f"  └─ 【特殊值】跳过 {special_vals}: 无有效列")
            continue
        mask = df[cols].isin(special_vals)
        df.loc[:, cols] = df[cols].where(~mask, np.nan)

        processed_cols.update(cols)
        print(f"  └─ 【特殊值】处理 {special_vals}: {len(cols)} 列")

    unprocess_cols = sorted([c for c in df.columns if c not in processed_cols])

    elapsed = time.time() - start_time
    print(f"  └─ 【特殊值】完成, df.shape: {df.shape}, 耗时 {elapsed:.2f} 秒")
    print(f"  └─ 【特殊值】未处理列： {unprocess_cols}")

    return df
    
    
def get_file_paths(root_dir):
    """
    遍历指定目录下所有文件，返回包含三类路径信息的DataFrame
    :param root_dir: 根目录Path对象
    :return: 包含相对路径、绝对路径、文件名(带后缀)的表格
    """
    root_dir = Path(root_dir)
    
    file_records = []
    match_list = ['*.csv'
                  , '*.xlsx'
                  , '*.xls'
                  #, '*.pkl' #会和data_XY冲突
                 ]
    print(f'注：get_file_paths只匹配{match_list}文件')
    for ext in match_list:
        for file_path in root_dir.rglob(ext):
            if file_path.is_file():
                file_records.append({
                    "绝对路径": str(file_path.resolve()),
                    "相对路径": str(file_path),
                    "文件名": file_path.name
                })
    return pd.DataFrame(file_records)
    
def ensure_paths(paths):
    """
    创建所有路径；若已存在则打印提示并列出目录下的文件/子目录名。
    
    参数:
        paths : dict
            形如 {'别名': '路径字符串', ...}，例如
            {'data_path': '../data/1_OFFLine_150w/1_td_Wai/',
             'data_dict_path': '../data/dict/',
             'path_output':    '../../filter_output/1_OFFLine_150w/1_td_Wai/'}
    """
    for alias, path in paths.items():
        if not os.path.exists(path):
            os.makedirs(path, exist_ok=True)
            print(f"=============================================================\n[新建]   {alias:<16s} -> {path}")
        else:
            print(f"=============================================================\n[已存在] {alias:<16s} -> {path}")
            if os.path.isdir(path):
                items = os.listdir(path)
                if not items:
                    print(f"           └─ 目录下为空")
                else:
                    print(f"           └─ 共 {len(items)} 项：")
                    for f in sorted(items):
                        full = os.path.join(path, f)
                        tag = '/' if os.path.isdir(full) else ''
                        print(f"              · {f}{tag}")
            else:
                print(f"           └─ 存在但不是目录（是文件），请检查路径")

def generate_month_column(data, input_date_col, output_date_col='month', input_date_format='%Y%m%d', output_date_format='%Y%m'):
    """
    参数:
        data: 输入的DataFrame
        input_date_col: 要转换的日期列名：
        output_date_col: 输出的月份列名
        input_date_format: 日期列的格式指令字符串,如'%Y-%m-%d'  '%Y%m%d'  '%Y/%m/%d'
        output_date_format: 输出的月份格式,如'%Y-%m-%d' '%Y%m%d'  '%Y/%m/%d'  '%Y%m'
    返回:
        添加了month列的DataFrame
    """
    data[output_date_col] = pd.to_datetime(data[input_date_col],format=input_date_format).dt.strftime(output_date_format).astype(int)
    return data

def list_difference(listA, listB, keep_order=True):
    """
    参数:
        listA, listB (list): 输入的两个列表
        keep_order (bool): 是否保留元素在listA中的原始顺序
    """
    if keep_order:
        setB = set(listB)
        listC = [x for x in listA if x not in setB]
    else:
        listC = list(set(listA) - set(listB))
    return listC

def list_union(listA, listB, keep_order=True):
    """
    参数:
        listA, listB (list): 输入的两个列表
        keep_order (bool): 是否保留元素在listA+listB中的原始顺序
    """
    if keep_order:
        listC = listA.copy()
        setA = set(listA)
        for x in listB:
            if x not in setA:
                listC.append(x)
                setA.add(x)
    else:
        listC = list(set(listA) | set(listB))
    return listC


def data_description(path, calc_cols=None, sep=',', encoding='utf-8', chunk_size=100000):
    """遍历路径下所有 CSV 文件，按列区分采样/全量两种模式做描述统计。"""
    from collections import defaultdict
    if os.path.isfile(path):
        files = [path]
    elif os.path.isdir(path):
        files = [os.path.join(path, f) for f in os.listdir(path)
                 if f.lower().endswith('.csv')]
    else:
        raise FileNotFoundError(f"路径不存在或不是有效的文件/目录: {path}")

    calc_cols = set(calc_cols) if calc_cols else set()
    all_results = []

    for file in files:
        fname = os.path.basename(file)

        # ---- 1. 只读 Header 获取列名与总列数 ----
        df_header = pd.read_csv(file, nrows=0, sep=sep, encoding=encoding)
        columns = df_header.columns.tolist()
        total_cols = len(columns)

        # ---- 2. 快速计算文件总行数 ----
        total_rows_file = 0
        with open(file, 'rb') as f:
            buf = bytearray(1024 * 1024)
            while True:
                n = f.readinto(buf)
                if not n:
                    break
                total_rows_file += buf[:n].count(b'\n')
        with open(file, 'rb') as f:
            f.seek(0, 2)
            if f.tell() > 0:
                f.seek(-1, 2)
                if f.read(1) != b'\n':
                    total_rows_file += 1
        total_rows_file = max(0, total_rows_file - 1)

        # 区分全量列与采样列
        full_cols = [c for c in columns if c in calc_cols]
        sample_cols = [c for c in columns if c not in calc_cols]

        # ---- 3. 采样列：读前 20 行 ----
        df_sample = None
        sample_rows = 0
        if sample_cols:
            df_sample = pd.read_csv(file, nrows=20, sep=sep, encoding=encoding, low_memory=False)
            sample_rows = len(df_sample)

        # ---- 4. 全量列：分块扫描（只遍历一次文件）----
        non_null_dict = defaultdict(int)  
        unique_dict = defaultdict(set)     
        if full_cols:
            reader = pd.read_csv(file, sep=sep, encoding=encoding,
                                 chunksize=chunk_size, low_memory=False)
            for chunk in reader:
                for col in full_cols:
                    if col not in chunk.columns:
                        continue
                    non_null_dict[col] += chunk[col].notna().sum()
                    unique_dict[col].update(chunk[col].dropna().unique())

        # ---- 5. 按原始列顺序组装结果 ----
        for col in columns:
            if col in full_cols:
                nn = non_null_dict.get(col, 0)
                uv = unique_dict.get(col, set())
                row = {
                    '文件名': fname,
                    '列名': col,
                    '文件总行数': total_rows_file,
                    '文件总列数': total_cols,
                    '总行数': total_rows_file,
                    '非空值行数': int(nn),
                    '空值行数': int(total_rows_file - nn),
                    '唯一值个数': len(uv),
                    '唯一值个数/总行数': round(len(uv) / total_rows_file, 4) if total_rows_file > 0 else 0,
                    '唯一值列表': list(uv)
                }
            else:
                if df_sample is not None and col in df_sample.columns:
                    non_null = df_sample[col].count()
                    null_count = sample_rows - non_null
                    unique_count = df_sample[col].nunique()
                    unique_ratio = unique_count / sample_rows if sample_rows > 0 else 0
                    unique_list = list(df_sample[col].unique())
                else:
                    non_null = null_count = unique_count = 0
                    unique_ratio = 0.0
                    unique_list = []

                row = {
                    '文件名': fname,
                    '列名': col,
                    '文件总行数': total_rows_file,
                    '文件总列数': total_cols,
                    '总行数': sample_rows,
                    '非空值行数': non_null,
                    '空值行数': null_count,
                    '唯一值个数': unique_count,
                    '唯一值个数/总行数': round(unique_ratio, 4),
                    '唯一值列表': unique_list
                }

            all_results.append(row)

        mode_info = []
        if sample_cols:
            mode_info.append(f"采样 {len(sample_cols)} 列")
        if full_cols:
            mode_info.append(f"全量 {len(full_cols)} 列")
        print(f"[完成] {fname}: 实际 {total_rows_file} 行 × {total_cols} 列 ({', '.join(mode_info)})")

    if not all_results:
        return pd.DataFrame(columns=['文件名', '列名', '文件总行数', '文件总列数'])

    result_df = pd.DataFrame(all_results)

    first_cols = ['文件名', '列名', '文件总行数', '文件总列数', '总行数']
    first_cols = [c for c in first_cols if c in result_df.columns]
    other_cols = [c for c in result_df.columns if c not in first_cols]
    result_df = result_df[first_cols + other_cols]

    return result_df

def file_info(file_path_list,month, target):
    # 生成包含各文件信息的DataFrame
    file_info = []
    for file_path in file_path_list:
        # 读取文件
        data_1row = pd.read_csv(file_path,nrows = 1)
        data_2col = pd.read_csv(file_path,usecols = [month,target])
        # 计算列
        all_cols = data_1row.columns.tolist()
        col_count = len(all_cols)
        # 计算行
        row_count = data_2col[target].count()
        #计算坏账率
        bad_rate = data_2col[target].mean()
        # 添加到结果列表
        file_info.append({
            '文件名': file_path,
            '样本个数': row_count,
            '列数': col_count,
            '坏账率': bad_rate,
            '列名': all_cols
        })
    print("正在循环计算file_path_list中文件的行列数据以及坏账率")
    df_file_info = pd.DataFrame(file_info)
    return df_file_info

def file_month_info(file_path_list,month, target):
    # 生成包含各文件信息的DataFrame
    file_info = pd.DataFrame()

    for file_path in file_path_list:
        # 读取文件
        data_2col = pd.read_csv(file_path,usecols = [month,target])

        tmp = data_2col.groupby(month)[target].agg(
            样本个数='count',
            坏样本数='sum',
            坏账率='mean'
        ).reset_index()
        tmp['file_name'] = file_path
        file_info = pd.concat([file_info,tmp], ignore_index=True)
    file_info = file_info[['file_name', month,'样本个数','坏样本数','坏账率']]
    print("正在循环计算file_path_list中文件的逐月样本数、坏账率")
    return file_info


# ======================================================================
# load_data：零全局依赖版本
# ======================================================================
def load_data(
    # ---------- 1. 路径/文件 ----------
    file,
    data_path,
    # ---------- 2. 列配置 ----------
    cal_cols,
    base_cols,
    target,
    input_date_col,
    output_date_col,
    X_left_on,
    Y_right_on,
    data_Y=None,
    # ---------- 3. 日期格式 ----------
    input_date_format="%Y%m%d",
    output_date_format="%Y%m",
    # ---------- 4. 特殊值处理 ----------
    rules=None,
    # ---------- 5. 调试/测试模式 ----------
    test=False,
    test_nrows=2000,
    # ---------- 6. 可选：注入自定义版本（不传则用外部已定义的同名函数） ----------
    list_union_func=None,
    special_values_func=None,
    generate_month_column_func=None,
):
    """
    CSV 数据加载流水线：
        header预判 → 读X → 特殊值替换 → merge Y（X无target时）→ 生成月份列
    业务配置全部参数化（零全局依赖业务变量）；
    工具函数（list_union / special_values / generate_month_column）
        优先使用调用方注入版本；未注入时复用外部同名函数。

    【必要参数】
        file, data_path, cal_cols, base_cols, target,
        input_date_col, output_date_col, X_left_on, Y_right_on
        data_Y  : X自带target时可传None

    【可选参数】
        input_date_format, output_date_format, rules,
        test, test_nrows,
        list_union_func, special_values_func, generate_month_column_func

    【返回】仅返回处理好的 DataFrame
    """

    # ---------- 0. 工具函数绑定（注入优先 → 否则外部同名） ----------
    if list_union_func is None:
        list_union_func = list_union            # 外部已定义同名
    if special_values_func is None:
        special_values_func = special_values    # 外部已定义同名
    if generate_month_column_func is None:
        generate_month_column_func = generate_month_column  # 外部已定义同名

    # -------- Step 0: header 预判 --------
    full_path = data_path + file
    data_head = pd.read_csv(full_path, nrows=0).columns.tolist()

    has_target = target in data_head
    has_month  = output_date_col in data_head
    has_raw_dt = input_date_col in data_head

    # cal_cols ∪ base_cols（保证基础字段也被读入）
    usecols = list_union_func(cal_cols, base_cols)

    # 根据 header 情况追加必须列
    if has_target:
        usecols = list_union_func(usecols, [target])
    else:
        left_on_list = [X_left_on] if isinstance(X_left_on, str) else list(X_left_on)
        usecols = list_union_func(usecols, left_on_list)
    if has_month:
        usecols = list_union_func(usecols, [output_date_col])
    elif has_raw_dt:
        usecols = list_union_func(usecols, [input_date_col])

    print(f"\n-------------【读取data_head】统计 len(data_head): {len(data_head)} -------------")
    print(f"  └─ 【判断是否有target】{'自带' if has_target else f'data_head内缺失target:【{target}】,需merge dataY'}")
    print(f"  └─ 【判断是否有month】 {'自带' if has_month else (f'由{input_date_col}生成' if has_raw_dt else '缺失')}")

    # -------- Step 1: 读X + 特殊值 --------
    t0 = time.time()
    read_nrows = test_nrows if test else None
    print(f"\n-------------【data_X读取中】 nrows: {read_nrows}, usecols个数：{len(usecols)} -------------")
    data = pd.read_csv(full_path, usecols=usecols, nrows=read_nrows)
    print(f"\n  └─ 【data_X读取完毕】 shape:{data.shape} , 耗时耗时：{time.time()-t0:.2f}s")

    if rules is None:
        print(f"  └─ 【特殊值】跳过（rules=None）")
    else:
        data = special_values_func(data, rules)

    # -------- Step 2: merge Y（X 无 target 时） --------
    t0 = time.time()
    if not has_target:
        if data_Y is None:
            raise ValueError(
                f"X 文件【{file}】未自带 target 列【{target}】，必须传入 data_Y 参数以完成 merge。"
            )
        data = data.merge(data_Y, left_on=X_left_on, right_on=Y_right_on, how="inner")
        print(f"  └─ 【merge Y】 完成, shape: {data.shape}, 耗时：{time.time()-t0:.2f}s")
    else:
        print(f"  └─ 【merge Y】 跳过")

    # -------- Step 3: 生成 / 格式化 month 列 --------
    t0 = time.time()
    if output_date_col in data.columns:
        if pd.api.types.is_datetime64_any_dtype(data[output_date_col]):
            data[output_date_col] = data[output_date_col].dt.strftime(output_date_format).astype(int)
        print(f"  └─ 【生成month】month列已有, 格式统一为【{output_date_format}】")
    elif input_date_col in data.columns:
        data = generate_month_column_func(
            data, input_date_col, output_date_col,
            input_date_format, output_date_format,
        )
        print(
            f"  └─ 【生成month】完成, 由【{input_date_col}】列生成【{output_date_col}】列, "
            f"格式【{output_date_format}】, 耗时：{time.time()-t0:.2f}s"
        )
    else:
        print(f"  └─ 【生成month】未完成, 警告：无法生成 {output_date_col}，缺少原始日期列")

    return data

# ======================================================================

# ========================筛选imp、corr前的拼表=======================

def merge_x_file(
    file_list: list,
    data_path: str,
    base_cols_dict: dict,
    calCols_fileName: pd.DataFrame,
    special_values,
    rules,
    data_Y: pd.DataFrame,
    X_left_on: list,
    Y_right_on: list
) -> pd.DataFrame:
    """
    批量读取多个文件，按公共key内连接拼接特征表，最后合并标签Y
    :param file_list: 需要循环读取的文件名列表
    :param data_path: csv文件根路径
    :param base_cols_dict: key:文件名, value:基础列列表
    :param calCols_fileName: 筛选后可用变量对照表，包含file_name、variable字段
    :param special_values: 特殊值处理函数
    :param rules: special_values使用的规则参数
    :param data_Y: 标签数据集
    :param X_left_on: X侧关联键
    :param Y_right_on: Y侧关联键
    :return: 拼接+清洗+合并标签后的总表data
    """
    data = pd.DataFrame()
    print('【======================【X拼表】======================')

    for file_name in file_list:
        print(f'file_name {file_name}')
        # 读取表头
        data_head = pd.read_csv(data_path + file_name, nrows=0).columns.tolist()
        base_cols = base_cols_dict[file_name]
        # 获取当前文件入选变量
        cal_cols = calCols_fileName[calCols_fileName['file_name'] == file_name]['variable'].unique().tolist()

        if len(cal_cols) == 0:
            print(f'file_Name:{file_name} 的指标均未入选, 该文件读取直接跳过')
            continue

        # 读取数据
        tmp_data = pd.read_csv(data_path + file_name, usecols=base_cols + cal_cols)

        # 拼接逻辑
        if data.shape[0] == 0:
            data = tmp_data.copy()
            print(file_name, "初始tmp_data.shape:", tmp_data.shape)
        else:
            join_keys = list(set(data.columns) & set(tmp_data.columns))
            if not join_keys:
                raise ValueError(f"{file_name} 与已有data无公共关联列，无法merge！")
            data = data.merge(tmp_data, on=join_keys, how='inner')
            print(file_name, "拼接后data.shape:", data.shape)

    # 特殊值处理
    data = special_values(data, rules)
    # 合并标签
    data = data.merge(data_Y, left_on=X_left_on, right_on=Y_right_on, how='inner')
    return data


#=======================指标筛选

def chunkSize_ifTest(filter_output, chunk_size=500, test=0, test_nrows=2000, test_cols_num=200):
    """
    根据测试模式标识，自动生成运行配置参数与输出路径
    :param chunk_size   : 特征分块读取的列数量，默认500
    :param test         : 测试模式开关，1=开启测试，0=正式运行，默认0
    :param test_nrows   : 测试模式读取行数上限，默认2000
    :param test_cols_num: 测试模式读取列数上限，默认200
    :return: chunk_size, test, test_nrows, test_cols_num, tmp_filter_output
    """
    # 分列读取的列数
    chunk_size = chunk_size

    # ============小样本测试模式配置================
    # 运行模式：1-测试模式，0-正式运行
    test = test
    # 测试模式启用行数限制；正式运行不限制(None)
    test_nrows = test_nrows if test == 1 else None
    # 测试模式启用列数限制；正式运行不限制(None)
    test_cols_num = test_cols_num if test == 1 else None
    # 测试模式路径追加test子目录，区分正式结果，避免文件覆盖
    tmp_filter_output = filter_output + 'test/' if test else filter_output
    
    # 打印当前运行配置信息
    print(f'测试模式状态: {test}, 测试模式行数: {test_nrows},测试模式列数: {test_cols_num}\n')
    print(f'输出路径:{tmp_filter_output}')
    
    return chunk_size, test, test_nrows, test_cols_num, tmp_filter_output


def calc_missing_rate(data, chunk_cols, file_name):
    """计算缺失率"""
    start = time.time()
    n_rows = data.shape[0]
    tmp_df = (1 - data[chunk_cols].count() / n_rows).to_frame().reset_index()
    tmp_df = tmp_df.rename(columns={'index': 'variable', 0: 'missingRate'})
    tmp_df['file_name'] = file_name
    print(f'  └─ 缺失率, 计算({len(chunk_cols)}列), 耗时: {time.time() - start:.2f}秒')
    return tmp_df

def calc_onevalue_rate(data, chunk_cols, file_name):
    """
    numpy 极值法：每列用 pd.Series.mode() 取出现最多的值
    再用 (data[col] == mode).mean() 求单一值率
    """
    start = time.time()
    n_rows = data.shape[0]
    rows = []
    
    for col in chunk_cols:
        s = data[col].dropna()
        if len(s) == 0:
            mode_val = np.nan
            rate = 1.0
        else:
            mode_val = s.mode().iloc[0] if not s.mode().empty else np.nan
            rate = (s == mode_val).mean() if pd.notna(mode_val) else 1.0
        
        rows.append({
            'variable': col,
            'onevalue_Rate': rate,
            'most_value': mode_val,
            '行数': n_rows,
            'file_name': file_name
        })
    
    print(f'  └─ 单一值率, 计算({len(chunk_cols)}列), 耗时: {time.time() - start:.2f}秒')
    return [pd.DataFrame(rows)]
#
# ====================IV计算优化版====================
#：可调严格程度的快速卡方分箱
#支持传入分箱点的快速卡方分箱
def chi_merge_fast(x, y, max_bins=4, init_bins=20, min_count_distr=0.05):
    """
    快速卡方分箱：先等频粗分，再卡方合并，含最小占比约束
    """
    total_samples = len(x)
    min_count = total_samples * min_count_distr
    
    # 第一步：等频粗分箱
    try:
        quantiles = np.percentile(x, np.linspace(0, 100, init_bins + 1))
        init_edges = np.unique(quantiles[1:-1])
    except:
        return np.array([])
    
    bin_indices = np.digitize(x, init_edges, right=True)
    n_init_bins = len(init_edges) + 1
    
    good_counts = np.bincount(bin_indices, weights=(y == 0).astype(int), minlength=n_init_bins)[:n_init_bins].astype(float)
    bad_counts = np.bincount(bin_indices, weights=(y == 1).astype(int), minlength=n_init_bins)[:n_init_bins].astype(float)
    bin_counts = good_counts + bad_counts
    
    bin_rep_values = np.zeros(n_init_bins)
    for i in range(n_init_bins):
        bin_mask = bin_indices == i
        if np.any(bin_mask):
            bin_rep_values[i] = np.max(x[bin_mask])
        else:
            bin_rep_values[i] = init_edges[i] if i < len(init_edges) else np.inf
    
    cur_good = good_counts.copy()
    cur_bad = bad_counts.copy()
    cur_count = bin_counts.copy()
    cur_rep = bin_rep_values.copy()
    n_cur_bins = n_init_bins
    
    # 第二步：卡方合并
    while n_cur_bins > 1:
        min_bin_count = np.min(cur_count)
        
        if n_cur_bins <= max_bins and min_bin_count >= min_count:
            break
        
        g1 = cur_good[:-1]
        g2 = cur_good[1:]
        b1 = cur_bad[:-1]
        b2 = cur_bad[1:]
        
        row1 = g1 + b1
        row2 = g2 + b2
        col_g = g1 + g2
        col_b = b1 + b2
        total = row1 + row2
        
        total_safe = np.where(total > 0, total, 1)
        
        e11 = row1 * col_g / total_safe
        e12 = row1 * col_b / total_safe
        e21 = row2 * col_g / total_safe
        e22 = row2 * col_b / total_safe
        
        chi2 = np.zeros(n_cur_bins - 1)
        mask = e11 > 0; chi2[mask] += (g1[mask] - e11[mask])**2 / e11[mask]
        mask = e12 > 0; chi2[mask] += (b1[mask] - e12[mask])**2 / e12[mask]
        mask = e21 > 0; chi2[mask] += (g2[mask] - e21[mask])**2 / e21[mask]
        mask = e22 > 0; chi2[mask] += (b2[mask] - e22[mask])**2 / e22[mask]
        
        chi2 = np.where(total == 0, 0, chi2)
        
        if min_bin_count < min_count:
            min_bin_idx = np.argmin(cur_count)
            
            if min_bin_idx == 0:
                merge_idx = 0
            elif min_bin_idx == n_cur_bins - 1:
                merge_idx = n_cur_bins - 2
            else:
                if chi2[min_bin_idx - 1] <= chi2[min_bin_idx]:
                    merge_idx = min_bin_idx - 1
                else:
                    merge_idx = min_bin_idx
        else:
            merge_idx = np.argmin(chi2)
        
        cur_good[merge_idx] += cur_good[merge_idx + 1]
        cur_bad[merge_idx] += cur_bad[merge_idx + 1]
        cur_count[merge_idx] += cur_count[merge_idx + 1]
        cur_rep[merge_idx] = cur_rep[merge_idx + 1]
        
        cur_good = np.delete(cur_good, merge_idx + 1)
        cur_bad = np.delete(cur_bad, merge_idx + 1)
        cur_count = np.delete(cur_count, merge_idx + 1)
        cur_rep = np.delete(cur_rep, merge_idx + 1)
        n_cur_bins -= 1
    
    if n_cur_bins <= 1:
        return np.array([])
    
    bin_edges_inner = np.zeros(n_cur_bins - 1)
    for i in range(n_cur_bins - 1):
        bin_edges_inner[i] = (cur_rep[i] + cur_rep[i+1]) / 2
    
    return bin_edges_inner

def calc_iv_vectorized(data, cal_cols, target, file_name,
                       bin_edges_dict=None,
                       max_bins=4):
    """
    向量化IV计算(支持传入分箱点,与scorecardpy输出格式一致)
    
    参数:
    ----
    data: pd.DataFrame, 数据集
    cal_cols: list, 要计算的变量列表
    target: str, target列名
    file_name: str, 文件名
    bin_edges_dict: dict or None, 分箱点字典 {变量名: array(内部边界)}
        - None(默认): 使用max_bins等频分箱自动计算
        - 传入dict: 使用传入的分箱点直接分箱(用于OOT等场景)
    max_bins: int, 等频分箱数
    
    返回:
    ----
    iv_result_list: list, 每个变量的分箱IV详情(DataFrame列表)
    bin_edges_dict_out: dict, 分箱点字典 {变量名: array(内部边界)}
        当bin_edges_dict为None时,返回计算出的分箱点
        当bin_edges_dict不为None时,返回传入的分箱点
    """
    # 筛选有效样本(target为0/1)
    data_iv = data[data[target].isin([0, 1])].copy()
    y_all = data_iv[target].values.astype(int)
    total_good_all = np.sum(y_all == 0)
    total_bad_all = np.sum(y_all == 1)
    
    iv_result_list = []
    bin_edges_dict_out = {}  # 存储分箱点
    
    for col in cal_cols:
        if pd.api.types.is_string_dtype(data[col]):
            continue
        
        x_all = data_iv[col].values.astype(float)
        
        missing_mask = np.isnan(x_all)
        n_missing = np.sum(missing_mask)
        x_valid = x_all[~missing_mask]
        y_valid = y_all[~missing_mask]
        total_valid = len(x_valid)
        total_count = total_valid + n_missing
        
        if len(x_valid) < max_bins or len(np.unique(x_valid)) <= 1:
            iv_result_list.append(pd.DataFrame({
                'variable': [col],
                'bin': ['missing'],
                'count': [total_count],
                'count_distr': [1.0],
                'good': [total_good_all],
                'bad': [total_bad_all],
                'badprob': [total_bad_all / total_count if total_count > 0 else 0],
                'woe': [0.0],
                'bin_iv': [0.0],
                'total_iv': [0.0],
                'breaks': ['missing'],
                'is_special_values': [True],
                'file_name': [file_name]
            }))
            bin_edges_dict_out[col] = np.array([])
            continue
        
        # ==========核心逻辑：等频分箱或使用传入的分箱点==========
        if bin_edges_dict is None or col not in bin_edges_dict:
            # 没有传入分箱点：max_bins等频分箱, 重复分位点自动合并
            _, qcut_edges = pd.qcut(x_valid, q=max_bins, retbins=True, duplicates='drop')
            bin_edges_inner = np.asarray(qcut_edges[1:-1], dtype=float)
        else:
            # 有传入分箱点：直接使用
            bin_edges_inner = bin_edges_dict[col]
        
        # 保存分箱点到输出dict
        bin_edges_dict_out[col] = bin_edges_inner.copy()
        
        # ==========以下是分箱+统计+计算逻辑(共用)==========
        # 分箱
        if len(bin_edges_inner) == 0:
            # 没有内部分箱边界(只有一个bin)
            n_bins = 1
            bin_counts = np.array([float(len(x_valid))])
            bin_good = np.array([float(np.sum(y_valid == 0))])
            bin_bad = np.array([float(np.sum(y_valid == 1))])
        else:
            bin_indices = np.digitize(x_valid, bin_edges_inner, right=True)
            n_bins = len(bin_edges_inner) + 1
            
            bin_counts = np.bincount(bin_indices, minlength=n_bins)[:n_bins].astype(float)
            bin_good = np.bincount(bin_indices, weights=(y_valid == 0).astype(int), minlength=n_bins)[:n_bins].astype(float)
            bin_bad = np.bincount(bin_indices, weights=(y_valid == 1).astype(int), minlength=n_bins)[:n_bins].astype(float)
        
        # 计算统计量
        count_distr = bin_counts / total_count
        badprob = np.where(bin_counts > 0, bin_bad / bin_counts, 0)
        
        good_distr = bin_good / total_good_all if total_good_all > 0 else np.zeros_like(bin_good)
        bad_distr = bin_bad / total_bad_all if total_bad_all > 0 else np.zeros_like(bin_bad)
        
        eps = 1e-10
        good_distr_safe = np.where(good_distr > 0, good_distr, eps)
        bad_distr_safe = np.where(bad_distr > 0, bad_distr, eps)
        
        woe = np.log(good_distr_safe / bad_distr_safe)
        bin_iv = (good_distr_safe - bad_distr_safe) * woe
        
        # 缺失值
        missing_good = np.sum(y_all[missing_mask] == 0) if n_missing > 0 else 0
        missing_bad = np.sum(y_all[missing_mask] == 1) if n_missing > 0 else 0
        missing_count = n_missing
        missing_count_distr = missing_count / total_count if total_count > 0 else 0
        missing_badprob = missing_bad / missing_count if missing_count > 0 else 0
        
        missing_good_distr = missing_good / total_good_all if total_good_all > 0 else 0
        missing_bad_distr = missing_bad / total_bad_all if total_bad_all > 0 else 0
        
        missing_good_safe = missing_good_distr if missing_good_distr > 0 else eps
        missing_bad_safe = missing_bad_distr if missing_bad_distr > 0 else eps
        missing_woe = np.log(missing_good_safe / missing_bad_safe)
        missing_bin_iv = (missing_good_safe - missing_bad_safe) * missing_woe
        
        # 总IV
        total_iv = np.sum(bin_iv) + missing_bin_iv
        
        # 构建分箱标签和breaks(按最低值从小到大)
        full_edges = np.concatenate([[-np.inf], bin_edges_inner, [np.inf]])
        
        bin_labels = []
        bin_breaks = []
        for i in range(n_bins):
            left = full_edges[i]
            right = full_edges[i+1]
            
            if np.isinf(left) and left < 0:
                if np.isinf(right) and right > 0:
                    label = '[-inf,inf]'
                else:
                    label = f'(-inf,{right:.2f}]'
            elif np.isinf(right) and right > 0:
                label = f'[{left:.2f},inf)'
            else:
                label = f'[{left:.2f},{right:.2f})'
            
            bin_labels.append(label)
            
            if np.isinf(right) and right > 0:
                bin_breaks.append('inf')
            else:
                bin_breaks.append(f'{right:.2f}')
        
        # 合并结果(missing箱排第一,其余升序)
        all_labels = ['missing'] + bin_labels
        all_counts = np.concatenate([[missing_count], bin_counts])
        all_count_distr = np.concatenate([[missing_count_distr], count_distr])
        all_good = np.concatenate([[missing_good], bin_good])
        all_bad = np.concatenate([[missing_bad], bin_bad])
        all_badprob = np.concatenate([[missing_badprob], badprob])
        all_woe = np.concatenate([[missing_woe], woe])
        all_bin_iv = np.concatenate([[missing_bin_iv], bin_iv])
        all_breaks = ['missing'] + bin_breaks
        all_is_special = [True] + [False] * n_bins
        
        df = pd.DataFrame({
            'variable': col,
            'bin': all_labels,
            'count': all_counts.astype(int),
            'count_distr': all_count_distr,
            'good': all_good.astype(int),
            'bad': all_bad.astype(int),
            'badprob': all_badprob,
            'woe': all_woe,
            'bin_iv': all_bin_iv,
            'total_iv': total_iv,
            'breaks': all_breaks,
            'is_special_values': all_is_special,
            'file_name': file_name
        })
        
        iv_result_list.append(df)
    
    return iv_result_list, bin_edges_dict_out


#=================================IV=================================


#============旧版PSI===========
# def sort_by_bin(psi_info, sep_col_val, is_category=False):
#     if is_category:
#         psi_info = psi_info.sort_values('bin')
#     else:
#         bins = psi_info['bin'].copy()
#         special_bins = [str(x) for x in sep_col_val if pd.notna(x)]
#         numeric_bins = bins[~bins.isin(special_bins + ['nan', 'NaN'])]

#         if not numeric_bins.empty:
#             def extract_bin_value(bin_str):
#                 if 'inf' in bin_str:
#                     return float('inf') if 'inf' in bin_str else float('-inf')
#                 try:
#                     return float(bin_str)
#                 except:
#                     return bin_str

#             psi_info['bin_order'] = psi_info['bin'].apply(extract_bin_value)
#             psi_info['bin_order'] = psi_info['bin_order'].astype('str')
#             psi_info = psi_info.sort_values('bin_order')
#             psi_info = psi_info.drop('bin_order', axis=1)
#         else:
#             psi_info = psi_info.sort_values('bin')

#     return psi_info.reset_index(drop=True)

# def bin_transform(series, splitlist, sep_col_val, is_category=False, right=True, endpoint='inf'):
#     mask = series.isna()
#     if is_category:
#         result = series.astype(str)
#     else:
#         if not splitlist:
#             bins = [-np.inf, np.inf]
#         else:
#             bins = [-np.inf] + splitlist + [np.inf]

#         result = pd.cut(series, bins=bins, right=right, include_lowest=True)
#         result = pd.Series(result, dtype='Int64').astype(str)
#         result[mask] = 'nan'
#     return result

# def calc_psi(base, test, col, splitlist=None, right=True, q=5, is_category=False, sep_col_val=[np.nan]):
#     base = pd.Series(base.values) if isinstance(base, pd.Series) else pd.Series(base)
#     test = pd.Series(test.values) if isinstance(test, pd.Series) else pd.Series(test)
#     if splitlist is None:
#         _base = base[~base.isin(sep_col_val)]
#         if _base.nunique() <= 1:
#             splitlist = []
#         elif is_category:
#             splitlist = [[v] for v in _base.unique()]
#         else:
#             splitlist = list(pd.qcut(_base, q=q, duplicates='drop', retbins=True)[1])[1:-1]
#             right = True
#     bin_base = bin_transform(base, splitlist, sep_col_val, is_category, right=right, endpoint='inf')
#     bin_test = bin_transform(test, splitlist, sep_col_val, is_category, right=right, endpoint='inf')
#     base_rate = bin_base.value_counts(normalize=True).reset_index().rename(columns={'index': 'bin', 0: 'base_rate'})
#     base_rate.bin = base_rate.bin.astype(str)
#     test_rate = bin_test.value_counts(normalize=True).reset_index().rename(columns={'index': 'bin', 0: 'test_rate'})
#     test_rate.bin = test_rate.bin.astype(str)
#     psi_info = base_rate.merge(test_rate, how='outer', on='bin')
#     psi_info = sort_by_bin(psi_info, sep_col_val=sep_col_val, is_category=is_category)
#     # 确保 base_rate 和 test_rate 列存在
#     if 'base_rate' not in psi_info.columns:
#         psi_info['base_rate'] = 0
#     if 'test_rate' not in psi_info.columns:
#         psi_info['test_rate'] = 0
#     psi_info[['base_rate', 'test_rate']] = psi_info[['base_rate', 'test_rate']].fillna(0)
#     psi_info.base_rate = psi_info.base_rate.apply(lambda x: x if x > 0 else 1 / len(base))
#     psi_info.test_rate = psi_info.test_rate.apply(lambda x: x if x > 0 else 1 / len(test))
#     psi_info['variable'] = col
#     psi_info['psi'] = psi_info.apply(lambda x: (x['base_rate'] - x['test_rate']) * log(x['base_rate'] / x['test_rate']), axis=1)
#     psi_info = psi_info.reset_index(drop=True)
#     psi_info = psi_info[['variable', 'bin', 'base_rate', 'test_rate', 'psi']]
#     return psi_info.psi.sum(), psi_info

#==========================================================

#========================PSI提效版本：20260728========================

def psi_calculation_optimized(data_base, data_test, cal_cols, file_name, q=10, base_month=None, test_month=None):
    """
    【通用版】已适配两种模式，仅计算传入的base/test数据集的PSI
    新增base_month/test_month参数，用于标识月份维度
    """
    psi_list = []
    psi_info_list = []
    
    # 遍历每个要计算的列
    for col in cal_cols:
        base_data = data_base[col]
        test_data = data_test[col]
        
        base_valid = base_data.dropna()
        test_valid = test_data.dropna()
        base_total = len(base_data)
        test_total = len(test_data)
        base_missing_count = base_data.isna().sum()
        test_missing_count = test_data.isna().sum()

        # 边界异常判断
        if len(base_valid) == 0 or len(test_valid) == 0:
            psi_info = pd.DataFrame({
                'variable': [col],
                'bin': ['nan'],
                'base_rate': [1.0 if len(base_valid)==0 else base_missing_count/base_total],
                'test_rate': [1.0 if len(test_valid)==0 else test_missing_count/test_total],
                'psi': [0.0],
                'base_month': [base_month],
                'test_month': [test_month],
                'file_name' : [file_name],
            })
            psi_info_list.append(psi_info)
            psi_list.append(pd.DataFrame({
                'variable': [col],
                'psi': [0.0],
                'base_month': [base_month],
                'test_month': [test_month],
                'file_name': [file_name],
            }))
            continue

        # !仅用base有效值计算分位数，等频分箱
        if base_valid.nunique() <= 1:
            bins = np.array([-np.inf, np.inf])
        else:
            quantiles = np.percentile(base_valid, np.linspace(0, 100, q+1))
            inner_bins = quantiles[1:-1]
            bins = np.concatenate([[-np.inf], inner_bins, [np.inf]])

        # 分箱：(left, right] 右闭
        base_binned = np.digitize(base_valid.values, bins[1:-1], right=True)
        test_binned = np.digitize(test_valid.values, bins[1:-1], right=True)

        n_bins = len(bins) - 1
        base_counts_valid = np.bincount(base_binned, minlength=n_bins)[:n_bins]
        test_counts_valid = np.bincount(test_binned, minlength=n_bins)[:n_bins]

        # 频率计算：分母=全部样本（含缺失）
        base_rate_valid = base_counts_valid / base_total
        test_rate_valid = test_counts_valid / test_total
        base_missing_rate = base_missing_count / base_total
        test_missing_rate = test_missing_count / test_total

        eps = 1e-10
        # 有效值分箱PSI
        br_safe = np.maximum(base_rate_valid, eps)
        tr_safe = np.maximum(test_rate_valid, eps)
        psi_values_valid = (br_safe - tr_safe) * np.log(br_safe / tr_safe)

        # 缺失箱PSI
        bm_safe = max(base_missing_rate, eps)
        tm_safe = max(test_missing_rate, eps)
        psi_missing = (bm_safe - tm_safe) * np.log(bm_safe / tm_safe)

        total_psi = psi_values_valid.sum() + psi_missing

        # 构造bin标签
        bin_labels = []
        for i in range(n_bins):
            left = bins[i]
            right = bins[i+1]
            l_str = "-inf" if np.isinf(left) else f"{left:.4f}"
            r_str = "inf" if np.isinf(right) else f"{right:.4f}"
            bin_labels.append(f"({l_str}, {r_str}]")

        # 拼接缺失箱
        all_bin_labels = bin_labels + ["nan"]
        all_base_rate = np.concatenate([base_rate_valid, [base_missing_rate]])
        all_test_rate = np.concatenate([test_rate_valid, [test_missing_rate]])
        all_psi = np.concatenate([psi_values_valid, [psi_missing]])

        # 构造PSI明细，新增月份标识
        psi_info = pd.DataFrame({
            "variable": col,
            "bin": all_bin_labels,
            "base_rate": all_base_rate,
            "test_rate": all_test_rate,
            "psi": all_psi,
            "file_name": file_name,
            "base_month": base_month,
            "test_month": test_month
        })
        psi_info_list.append(psi_info)

        # 构造PSI汇总，新增月份标识
        psi_list.append(pd.DataFrame({
            "variable": [col],
            "psi": [total_psi],
            "file_name": [file_name],
            "base_month": [base_month],
            "test_month": [test_month]
        }))
    
    # 合并当前cal_cols的结果返回
    #return psi_list,psi_info_list
    return pd.concat(psi_list, ignore_index=True), pd.concat(psi_info_list, ignore_index=True)
#================================================

def mono_increase(ll):
    return all([ll[i+1] < ll[i+2] for i in range(len(ll)-2)])

def mono_decrease(ll):
    return all([ll[i+1] > ll[i+2] for i in range(len(ll)-2)])

def calc_monotonicity(iv_df, mono_increase, mono_decrease):
    """
    基于 iv_df 计算各指标的单调性（递增/递减）
    
    参数:
        iv_df: pd.DataFrame, 包含 file_name, variable, badprob 列的分箱IV结果
        mono_increase: function, 递增单调性判断函数
        mono_decrease: function, 递减单调性判断函数
    
    返回:
        pd.DataFrame, 单调性结果（file_name, variable, mono_increase, mono_decrease）
    """
    mono_list = []
    pass_list = []
    
    # 按 file_name + variable 分组遍历
    for (file_name, variable), df_col in iv_df.groupby(['file_name', 'variable']):
        badprob_list = df_col['badprob'].dropna().tolist()
        
        if len(badprob_list) <= 2:
            # 分箱数太少，跳过
            pass_list.append({
                'file_name': file_name,
                'variable': variable,
                'mono_increase': 'pass',
                'mono_decrease': 'pass'
            })
        else:
            # 计算单调性
            mono_list.append({
                'file_name': file_name,
                'variable': variable,
                'mono_increase': mono_increase(badprob_list),
                'mono_decrease': mono_decrease(badprob_list)
            })
    
    # -------- 修复：先由字典列表生成DataFrame --------
    mono_df = pd.DataFrame(mono_list)
    pass_df = pd.DataFrame(pass_list)

    # 合并正常计算 + 跳过样本
    result_df = pd.concat([mono_df, pass_df], ignore_index=True)
    result_df = result_df[['file_name', 'variable', 'mono_increase', 'mono_decrease']]
    
    # 打印统计
    print(f'--- 单调性计算完成 ---')
    #print(f'  单调增: {(result_df["mono_increase"] == True).sum()} 个')
    #print(f'  单调减: {(result_df["mono_decrease"] == True).sum()} 个')
    normal_cnt = len(mono_df)
    mono_ok = (result_df["mono_increase"] == True).sum() + (result_df["mono_decrease"] == True).sum()
    #print(f'  不单调: {normal_cnt - mono_ok} 个')
    if len(pass_df) > 0:
        print(f'  跳过(分箱≤2): {len(pass_df)} 个')
    print(f'  总计: {len(result_df)} 个变量')
    
    return result_df


# ---------------------- 生成单调性标签函数 ----------------------
def get_mono_tag(row, prefix):
    inc_flag = row[f"{prefix}_mono_inc"]
    dec_flag = row[f"{prefix}_mono_dec"]
    if inc_flag == "pass" or dec_flag == "pass":
        return "pass"
    elif inc_flag is True:
        return "递增"
    elif dec_flag is True:
        return "递减"
    else:
        return "不单调"

#---------------------- 判断状态分类 ----------------------
def mono_status(row):
    base_tag = row["base_单调性"]
    test_tag = row["test_单调性"]
    key = (base_tag, test_tag)
    mapping = {
        ("不单调", "不单调"): "均不单调",
        ("递增", "递增"): "均增",
        ("递减", "递减"): "均减",
        ("递增", "递减"): "增→减",
        ("递减", "递增"): "减→增",
        ("递增", "不单调"): "增→pass",
        ("递减", "不单调"): "减→pass",
        ("不单调", "递增"): "pass→增",
        ("不单调", "递减"): "pass→减",
    }
    return mapping.get(key, "其他(存在不单调)")

def static_bins(Cols_Info, bins_config):
    """
    按指定分箱统计各指标分布（支持数值分箱 + 分类变量直接统计）
    
    参数:
        Cols_Info: pd.DataFrame, 含各统计量列的指标概览数据
        bins_config: dict, 分箱配置：
            - 数值型列: {列名: [分箱边界列表]}  → 用 pd.cut 分箱
            - 分类列（字符串）: {列名: None} 或 {列名: []}  → 直接 value_counts 统计分类
    
    返回:
        pd.DataFrame, 分箱统计结果（按统计量、分箱下界/分类序排序）
    """
    df = Cols_Info.copy()
    print(f"输入数据：共 {len(df)} 个指标")
    
    all_stats = []
    total_count = len(df)
    
    for stat_name, bins in bins_config.items():
        if stat_name not in df.columns:
            print(f"  列 {stat_name} 不存在，跳过")
            continue
        
        col_data = df[stat_name]
        
        # ---------- 情况1：有分箱边界列表 → 数值列用 pd.cut ----------
        if isinstance(bins, list) and len(bins) > 0:
            bin_series = pd.cut(col_data, bins=bins, right=False, include_lowest=True)
            dist = bin_series.value_counts().reset_index()
            dist.columns = ['分箱区间', '指标个数']
            dist['_sort_key'] = dist['分箱区间'].apply(lambda x: x.left if pd.notna(x) else -np.inf)  # 按左边界排序
        
        # ---------- 情况2：bins=None 或空list → 分类列直接 value_counts ----------
        else:
            dist = col_data.value_counts(dropna=False).reset_index()
            dist.columns = ['分箱区间', '指标个数']
            # 分类列排序：分类名转字符串比较（NaN放最后）
            dist['_sort_key'] = dist['分箱区间'].apply(
                lambda x: '' if pd.isna(x) else str(x))
        
        dist['占比'] = (dist['指标个数'] / total_count).round(4)
        dist['统计量'] = stat_name
        all_stats.append(dist)
    
    result = pd.concat(all_stats, ignore_index=True)
    result = result.sort_values(['统计量', '_sort_key'], ascending=[True, True]).reset_index(drop=True)
    result = result[['统计量', '分箱区间', '指标个数', '占比']]
    
    # 每个统计量末尾加 Total 行
    final_rows = []
    for stat_name, grp in result.groupby('统计量', sort=False):
        final_rows.append(grp)
        final_rows.append(pd.DataFrame([{
            '统计量': stat_name,
            '分箱区间': 'Total',
            '指标个数': grp['指标个数'].sum(),
            '占比': 1.0000
        }]))
    
    return pd.concat(final_rows, ignore_index=True)

def filter_cols(cols_info, filter_config):
    """
    按配置规则筛选指标
    
    参数:
        cols_info: pd.DataFrame, 指标概览数据（含各统计量列）
        filter_config: list, 筛选规则配置，每条规则为 dict:
            {
                '统计量':    列名, 如 'total_iv' / '单调状态',
                '符号':     方向, 可选 '>', '<', '>=', '<=', '==', '!=',
                              特殊操作：'in'（包含列表内任意值）、'not in'（不包含）
                'threshold': 阈值, 
                              - 数值/字符串比较: 传单个值, None=跳过
                              - 'in'/'not in': 传列表, 如 ['均增','均减'], 空列表=跳过
            }
    
    返回:
        (pd.DataFrame, pd.DataFrame): (筛选结果, 筛选统计明细)
    """
    df = cols_info.copy()    
    op_map = {
        '>':      lambda s, v: s > v,
        '<':      lambda s, v: s < v,
        '>=':     lambda s, v: s >= v,
        '<=':     lambda s, v: s <= v,
        '==':     lambda s, v: s == v,
        '!=':     lambda s, v: s != v,
        'in':     lambda s, v: s.isin(v),
        'not in': lambda s, v: ~s.isin(v),
    }
    
    def _skip(threshold):
        # 判断是否跳过：None 跳过；in/not in 时空列表跳过
        return threshold is None or (isinstance(threshold, list) and len(threshold) == 0)
    
    total_initial = len(df)
    stats_rows = [{'步骤':'初始','规则':'-','删除个数':0,'剩余个数':total_initial,'累计删除率':'0.00%'}]

    for rule in filter_config:
        col, op, threshold = rule['统计量'], rule['符号'], rule['threshold']
        
        # 规则描述（in/not in 把列表打出来）
        if isinstance(threshold, list):
            rule_desc = f'{op} {threshold}'
        else:
            rule_desc = f'{op} {threshold}'
        
        if _skip(threshold) or col not in df.columns:
            reason = '列不存在' if col not in df.columns else ('阈值为空' if threshold is None else '列表为空')
            stats_rows.append({'步骤':col,'规则':rule_desc,'删除个数':f'（{reason}）','剩余个数':len(df),'累计删除率':f'{(total_initial-len(df))/total_initial:.2%}'})
            continue
        
        before = len(df)
        df = df[op_map[op](df[col], threshold)].reset_index(drop=True)
        deleted = before - len(df)
        stats_rows.append({'步骤':col,'规则':rule_desc,'删除个数':deleted,'剩余个数':len(df),'累计删除率':f'{(total_initial-len(df))/total_initial:.2%}'})

    total_deleted = total_initial - len(df)
    stats_rows.append({'步骤':'最终','规则':'-','删除个数':total_deleted,'剩余个数':len(df),'累计删除率':f'{total_deleted/total_initial:.2%}'})
    filter_stats = pd.DataFrame(stats_rows)
    print(f'初始指标：{total_initial} 个，最终保留：{len(df)} 个，删除：{total_deleted} 个')
    return df, filter_stats

# ========= 筛选过程统计 =========
def append_filter_row(filter_stats_df, new_row):
    """
    追加/更新筛选统计行，自动维护"最终"汇总行
    入参 new_row 仅需三个key：步骤、规则、删除个数
    逻辑：
        1. 按 (步骤, 规则) 匹配，若已存在则覆盖该行的删除个数，并重算后续所有行
        2. 若不存在则追加新行
        3. 全程自动维护"最终"汇总行
    """
    df = filter_stats_df.copy()

    # 1. 先移除旧的"最终"行，方便递推
    df = df[df["步骤"] != "最终"].reset_index(drop=True)

    # 2. 取初始基准
    init_total = df.loc[df["步骤"] == "初始", "剩余个数"].iloc[0]

    step = new_row["步骤"]
    rule = new_row["规则"]
    del_cnt = new_row["删除个数"]

    # 3. 判断是否已存在同(步骤, 规则)的行
    mask = (df["步骤"] == step) & (df["规则"] == rule)
    if mask.any():
        # 已存在 → 覆盖删除个数，从该行开始往后重算
        idx = df[mask].index[0]
        df.loc[idx, "删除个数"] = del_cnt
        # 从 idx 开始往后全部重新递推
        for i in range(idx, len(df)):
            if i == 0:
                prev_left = init_total
            else:
                prev_left = df.loc[i - 1, "剩余个数"]
            cur_del = df.loc[i, "删除个数"]
            df.loc[i, "剩余个数"] = prev_left - cur_del
            df.loc[i, "累计删除率"] = f"{(init_total - df.loc[i, '剩余个数']) / init_total * 100:.2f}%"
    else:
        # 不存在 → 追加新行
        last_left = df.iloc[-1]["剩余个数"]
        left_cnt = last_left - del_cnt
        del_rate = f"{(init_total - left_cnt) / init_total * 100:.2f}%"
        new_line = pd.DataFrame([{
            "步骤": step,
            "规则": rule,
            "删除个数": del_cnt,
            "剩余个数": left_cnt,
            "累计删除率": del_rate
        }])
        df = pd.concat([df, new_line], ignore_index=True)

    # 4. 自动追加"最终"汇总行
    final_left = df.iloc[-1]["剩余个数"]
    final_del = init_total - final_left
    final_rate = f"{final_del / init_total * 100:.2f}%"
    final_line = pd.DataFrame([{
        "步骤": "最终",
        "规则": "-",
        "删除个数": final_del,
        "剩余个数": final_left,
        "累计删除率": final_rate
    }])
    df = pd.concat([df, final_line], ignore_index=True)
    return df



#==================重要性=====================

def get_lgb_params(k=5, random_state=42, ifprint = False, **kwargs):
    """
    设置重要性计算的LightGBM模型参数。
    参数:
        k: int, K 折交叉的总折数，默认 5
        random_state：随机种子
        **kwargs: 额外参数，可覆盖默认值
    """
    default_params = {
        'objective': 'binary',
        'metric': 'auc',
        'learning_rate': 0.05,
        'max_depth': 2,
        'num_leaves': 4,
        'min_data_in_leaf': 500,
        'bagging_freq': 1,
        'bagging_fraction': 0.7,
        'feature_fraction': 0.7,
        'lambda_l1': 20,
        'lambda_l2': 20,
        'num_threads': 1,   # mac上测试 关键！关闭多线程
        'n_jobs':1      
    }
    
    default_params.update(kwargs)
    
    if ifprint:
        print(f"\n重要性计算：\n模型参数：")
        {format_output(default_params)}
    else:
         print('\n如果要打印参数，请设置 get_lgb_params的 ifprint = True')

    print(f'\n折数: 【{k}】折交叉, KFold()方法的随机种子【{random_state}】')
    return default_params,k,random_state

def kfold_lgb_importance(data, cal_cols, target, k, final_params,
                         shuffle=True, random_state=42, early_stopping_rounds=10,
                         num_boost_round=100):
    from sklearn.model_selection import KFold
    """
    k折交叉训练LGB，统计每个特征在多少折上gain>0（入模次数+入模率）
    
    参数:
        data: pd.DataFrame, 完整数据（含target + cal_cols）
        cal_cols: list,        本chunk要评估的特征列
        target: str,           目标列名（值为0/1）
        k: int,                折数
        final_params: dict,    LGB训练参数
        shuffle: bool,         KFold是否打乱
        random_state: int,     随机种子
        early_stopping_rounds,num_boost_round: LGB训练参数
    
    返回:
        pd.DataFrame, 每列一行，列：variable / imp>0次数 / 入模率 / {k}折均入模label
    """

    # 取target在0/1里的样本 + X/y对齐
    mask = data[target].isin([0, 1])
    X = data.loc[mask, list_intersection(data.columns.tolist(), cal_cols)].copy()
    y = data.loc[mask, target].copy()
    cols = X.columns.tolist()

    # 字典初始化：每个特征的入模次数统计
    feat_cnt = {c: 0 for c in cols}

    # k折
    kf = KFold(n_splits=k, shuffle=shuffle, random_state=random_state)
    for train_idx, val_idx in kf.split(X):
        lgb_train = lgb.Dataset(X.iloc[train_idx], y.iloc[train_idx])
        lgb_test  = lgb.Dataset(X.iloc[val_idx],   y.iloc[val_idx], reference=lgb_train)
        model = lgb.train(train_set=lgb_train,
                          early_stopping_rounds=early_stopping_rounds,
                          num_boost_round=num_boost_round,
                          params=final_params,
                          valid_sets=lgb_test,
                          verbose_eval=False)
        # 逐特征累加 gain>0 的折数
        gains = model.feature_importance('gain')
        for c, g in zip(cols, gains):
            if g > 0:
                feat_cnt[c] += 1

    # 转 DataFrame
    rows = []
    for c in cols:
        cnt = feat_cnt[c]
        rows.append({
            'variable': c,
            'imp>0次数': cnt,
            '入模率':   cnt / k,
            f'{k}折均入模label': 1 if cnt == k else 0,
        })
    return pd.DataFrame(rows)


#======================= 快速计算corr =========================
def fast_corr_filter(df, cols, target=None, corr_threshold=0.9,
                           keep_strategy='higher_iv', iv_map=None, verbose=True):
    """
    纯numpy向量化：一次算完整 corr 矩阵，贪心筛选（left_first 直接按 IV 从高到低排）
    """
    cols = [c for c in cols if c in df.columns]
    n_col = len(cols)
    if verbose:
        print(f'[corr筛选] 输入 {n_col} 列，阈值 |corr|>={corr_threshold}，策略={keep_strategy}')

    # ---------- 1. 优先级分（分高的留）----------
    # left_first：外部已按 IV 排好序传入 → 分数直接用 n_col - i
    # 其他策略：算真实分
    if keep_strategy == 'left_first' and iv_map is not None:
        # 就算策略写 left_first，有 iv_map 就用真实 IV 打分（保证留 IV 高的）
        score_arr = np.array([iv_map.get(c, 0) for c in cols], dtype=np.float64)
    elif keep_strategy == 'left_first':
        score_arr = np.array([n_col - i for i in range(n_col)], dtype=np.float64)
    elif keep_strategy == 'lower_nan':
        score_arr = np.array([-df[c].isna().mean() for c in cols], dtype=np.float64)
    else:  # higher_iv
        if iv_map is not None:
            score_arr = np.array([iv_map.get(c, 0) for c in cols], dtype=np.float64)
        else:
            y = df[target].astype(int).values
            good = (y == 0).sum()
            bad  = (y == 1).sum()
            scores = np.zeros(n_col, dtype=np.float64)
            for idx, c in enumerate(cols):
                x = df[c].values.astype(float)
                mask = ~np.isnan(x)
                try:
                    q = np.nanquantile(x[mask], np.linspace(0, 1, 11))
                    q = np.unique(q)
                    bin_idx = np.digitize(x, q[1:-1])
                    bin_idx[~mask] = len(q)
                    iv = 0
                    for b in range(len(q)):
                        in_bin = (bin_idx == b)
                        g = ((y == 0) & in_bin).sum() / max(good, 1)
                        b_ = ((y == 1) & in_bin).sum() / max(bad, 1)
                        if g > 0 and b_ > 0:
                            iv += (b_ - g) * np.log(b_ / g)
                    scores[idx] = iv
                except:
                    scores[idx] = 0
            score_arr = scores

    # ---------- 2. 算完整 corr 矩阵 ----------
    arr = df[cols].values.astype(np.float32)
    notnan = (~np.isnan(arr)).astype(np.float32)
    n_valid = notnan.T @ notnan
    arr[np.isnan(arr)] = 0

    sums = arr.sum(axis=0)
    cnts = notnan.sum(axis=0)
    mu = sums / np.where(cnts > 0, cnts, 1)
    arr_c = arr - mu
    ss = (arr_c ** 2).sum(axis=0) / np.where(cnts > 0, cnts, 1)
    sd = np.sqrt(ss)
    sd[sd == 0] = np.nan
    arr_z = arr_c / np.where(sd == 0, 1, sd)
    arr_z[np.isnan(arr_z)] = 0

    dot = arr_z.T @ arr_z
    with np.errstate(divide='ignore', invalid='ignore'):
        corr_mat = dot / np.where(n_valid > 1, n_valid, 1)
    np.fill_diagonal(corr_mat, 0)
    corr_abs = np.abs(corr_mat)

    # ---------- 3. 贪心筛选（按分数低→高删）----------
    order = np.argsort(score_arr)               # 低分在前，先检查/先被删
    kept_mask = np.ones(n_col, dtype=bool)

    for rank, i in enumerate(order):
        if not kept_mask[i]:
            continue
        higher = order[rank + 1:]
        higher_kept = higher[kept_mask[higher]]
        if len(higher_kept) == 0:
            continue
        if (corr_abs[i, higher_kept] >= corr_threshold).any():
            kept_mask[i] = False

    kept = [cols[i] for i in range(n_col) if kept_mask[i]]
    if verbose:
        print(f'[corr筛选] 保留 {len(kept)}/{n_col} 列，删除 {n_col - len(kept)} 列')
    return kept
#=======================建模=========================

#=======================搜参=========================
def KS_auc_inner(target,pred):
    fpr,tpr,threshold=metrics.roc_curve(target,pred)
    KS  = max(abs(tpr-fpr))
    auc = metrics.auc(fpr,tpr)
    return KS,auc

def lgb_bayesopt(data_final, data_oot, features, target, auc_threshold, max_evals, num_boost_round, trials, **kwargs):
    # 定义参数搜索空间（包含random_state）
    space = {
        'learning_rate': hp.loguniform('learning_rate', np.log(0.01), np.log(0.5)),
        'max_depth': hp.quniform('max_depth', 2, 4, 1),
        'max_bin': hp.quniform('max_bin', 20, 255, 5),
        'min_data_in_leaf': hp.quniform('min_data_in_leaf', 20, 1000, 10),
        'bagging_fraction': hp.uniform('bagging_fraction', 0.6, 1.0),
        'bagging_freq': hp.quniform('bagging_freq', 1, 10, 1),
        'feature_fraction': hp.uniform('feature_fraction', 0.6, 1.0),
        'lambda_l1': hp.quniform('lambda_l1', 1, 100, 1),
        'lambda_l2': hp.quniform('lambda_l2', 1, 100, 1),
        'random_state': hp.quniform('random_state', 1, 100000, 1)  # 新增: 1-100000内的整数
    }

    # 提供了一部分固定好的超参数，并且对传入的超参数进行了整型处理
    def handle_params(params):
        params['num_leaves']   = pow(2, params['max_depth'])
        params['objective']    = 'binary'
        params['metric']       = 'auc'
        params['is_unbalance'] = False
        params['verbosity']    = -1
        params['n_jobs']       = -1
        
        params['num_threads']  = 1,   # mac上测试 关键！关闭多线程
        params['n_jobs']       = 1     
        # 需要整型处理的参数(新增random_state)
        for parameter_name in ['max_depth', 'num_leaves', 'max_bin', 'min_data_in_leaf',
                              'bagging_freq', 'lambda_l1', 'lambda_l2', 'random_state', 'n_jobs']:
            params[parameter_name] = int(params[parameter_name])
        return params

    # 对模型的训练过程
    def objective(hyperparameters):
        params = hyperparameters.copy()
        params = handle_params(params)

        # 从超参数中获取当前的random_state
        current_random_state = int(params['random_state'])

        # 使用当前的random_state进行数据划分
        train_x, test_x, train_y, test_y = train_test_split(
            data_final[features + ['weight']],
            data_final[target],
            test_size=0.3,
            random_state=current_random_state
        )

        # 构建lgb数据集
        lgb_train = lgb.Dataset(train_x[features], train_y, weight=train_x['weight'])
        lgb_test = lgb.Dataset(test_x[features], test_y, weight=test_x['weight'])
        model = lgb.train(
            params,
            lgb_train,
            num_boost_round=num_boost_round,
            valid_sets=lgb_test,
            early_stopping_rounds=10,
            verbose_eval=100,
            # callbacKS=[lgb.log_evaluation(0), lgb.early_stopping(10)]
        )

        # 预测各数据集
        pre_train = model.predict(train_x[features]  , num_iteration=model.best_iteration)
        pre_test  = model.predict(test_x[features]   , num_iteration=model.best_iteration)
        pre_oot   = model.predict(data_oot[features] , num_iteration=model.best_iteration)
        KS_train, auc_train = KS_auc_inner(train_y , pre_train)
        KS_test, auc_test   = KS_auc_inner(test_y  , pre_test)
        KS_oot, auc_oot     = KS_auc_inner(data_oot[target], pre_oot)

        # 过拟合判定
        if abs(auc_test - auc_train) / auc_train <= auc_threshold:
            status = STATUS_OK
        else:
            status = STATUS_FAIL
        return {
            'loss': -auc_test,  # 目标函数最小化 -auc_test，等效于最大化auc_test
            'hyperparameters': hyperparameters,
            'KS_train': KS_train,
            'KS_test': KS_test,
            'KS_oot': KS_oot,
            'AUC_train': auc_train,
            'AUC_test': auc_test,
            'AUC_oot': auc_oot,
            'status': status
        }

    # 贝叶斯优化搜索最优参数
    # 注: 如果不声明return_argmin=False，返回参数不能直接使用
    # fmin是Hyperopt库中的贝叶斯优化方法，用于超参数调优
    params_best = fmin(
        fn=objective,   # objective中定义的Loss = -auc_test, min(Loss)=max(auc_test)
        space=space,
        algo=tpe.suggest,
        max_evals=max_evals,
        trials=trials,
        return_argmin=False
    )
    return params_best

# 处理bayes_result

def gen_bayes_result(trials):
    loss_list=[]
    hyperparameters_list=[]
    KS_train_list=[]
    KS_test_list=[]
    KS_oot_list=[]
    auc_train_list=[]
    auc_test_list=[]
    auc_oot_list=[]
    status_list=[]
    for i in range(0,len(trials.results),1):
        loss_list.append(trials.results[i]['loss'])
        hyperparameters_list.append(str(trials.results[i]['hyperparameters']))
        KS_train_list.append(trials.results[i]['KS_train'])
        KS_test_list.append(trials.results[i]['KS_test'])
        KS_oot_list.append(trials.results[i]['KS_oot'])
        auc_train_list.append(trials.results[i]['AUC_train'])
        auc_test_list.append(trials.results[i]['AUC_test'])
        auc_oot_list.append(trials.results[i]['AUC_oot'])
        status_list.append(trials.results[i]['status'])
        bayes_result=pd.DataFrame({
            'loss' :loss_list,
            'hyperparameters':hyperparameters_list,
            'KS_train' :KS_train_list,
            'KS_test'  :KS_test_list,
            'KS_oot'   :KS_oot_list,
            'AUC_train':auc_train_list,
            'AUC_test' :auc_test_list,
            'AUC_oot'  :auc_oot_list,
            'status'   :status_list
            })
    return bayes_result

def gen_bayes_result_rank(bayes_result, KS_gap=0.03, weight_config: dict = None):
    """
    贝叶斯特征结果筛选 + 多维度排名 + 综合得分排序
    :param bayes_result: 贝叶斯输出结果表
    :param KS_gap: train-test KS最大允许差值阈值
    :param weight_config: 综合rank权重配置字典，外置可自定义
        默认配置：
        {
            "rank_KS_oot": 0.3,
            "rank_AUC_oot": 0.3,
            "rank_train_oot_AUC_gap": 0.2,
            "rank_train_oot_KS_gap": 0.2
        }
    :return: 增加各类gap、单项排名、综合rank后的结果DataFrame
    """
    # 默认权重（和你原始逻辑完全一致）
    default_weight = {
        "rank_KS_oot": 0.3,
        "rank_AUC_oot": 0.3,
        "rank_train_oot_AUC_gap": 0.2,
        "rank_train_oot_KS_gap": 0.2
    }
    if weight_config is None:
        weight_config = default_weight.copy()
    else:
        # 简单校验传入key合法性
        required_keys = set(default_weight.keys())
        if set(weight_config.keys()) != required_keys:
            raise KeyError(f"权重配置必须包含key：{required_keys}")
        # 可选：校验权重总和接近1
        if abs(sum(weight_config.values()) - 1) > 1e-4:
            print("⚠️ 警告：各项权重总和不等于1，请确认配置合理性！")

    # 筛选ok且train/test KS差值达标
    bayes_result = bayes_result[(bayes_result['status'] == 'ok') &
                                (abs(bayes_result['KS_train'] - bayes_result['KS_test']) < KS_gap)].sort_values(
        by=['KS_test', 'KS_oot'], ascending=False)

    # 新增各类AUC、KS差距字段
    bayes_result['train_test_KS_gap'] = abs(bayes_result['KS_train'] - bayes_result['KS_test'])
    bayes_result['train_oot_KS_gap'] = abs(bayes_result['KS_train'] - bayes_result['KS_oot'])
    bayes_result['test_oot_KS_gap'] = abs(bayes_result['KS_test'] - bayes_result['KS_oot'])

    bayes_result['train_test_AUC_gap'] = abs(bayes_result['AUC_train'] - bayes_result['AUC_test'])
    bayes_result['train_oot_AUC_gap'] = abs(bayes_result['AUC_train'] - bayes_result['AUC_oot'])
    bayes_result['test_oot_AUC_gap'] = abs(bayes_result['AUC_test'] - bayes_result['AUC_oot'])

    # ========== 单项指标排名 ==========
    # KS系列（数值越大排名越靠前，降序）
    bayes_result['rank_KS_train'] = bayes_result['KS_train'].rank(ascending=False)
    bayes_result['rank_KS_test'] = bayes_result['KS_test'].rank(ascending=False)
    bayes_result['rank_KS_oot'] = bayes_result['KS_oot'].rank(ascending=False)

    # AUC系列（数值越大排名越靠前，降序）
    bayes_result['rank_AUC_train'] = bayes_result['AUC_train'].rank(ascending=False)
    bayes_result['rank_AUC_test'] = bayes_result['AUC_test'].rank(ascending=False)
    bayes_result['rank_AUC_oot'] = bayes_result['AUC_oot'].rank(ascending=False)

    # KS_GAP（差距越小排名越靠前，升序）
    bayes_result['rank_train_test_KS_gap'] = bayes_result['train_test_KS_gap'].rank(ascending=True)
    bayes_result['rank_train_oot_KS_gap'] = bayes_result['train_oot_KS_gap'].rank(ascending=True)
    bayes_result['rank_test_oot_KS_gap'] = bayes_result['test_oot_KS_gap'].rank(ascending=True)

    # AUC_GAP（差距越小排名越靠前，升序）
    bayes_result['rank_train_test_AUC_gap'] = bayes_result['train_test_AUC_gap'].rank(ascending=True)
    bayes_result['rank_train_oot_AUC_gap'] = bayes_result['train_oot_AUC_gap'].rank(ascending=True)
    bayes_result['rank_test_oot_AUC_gap'] = bayes_result['test_oot_AUC_gap'].rank(ascending=True)

    # ========== 使用外置权重计算综合rank ==========
    bayes_result['综合rank'] = 0
    for col_name, w in weight_config.items():
        bayes_result['综合rank'] += bayes_result[col_name] * w

    # 综合rank越小越好，升序排列
    bayes_result_rank = bayes_result.sort_values(by=['综合rank'], ascending=True)
    return bayes_result_rank



# =======评估效果=========

def get_exnp_intv(pred_list, min_score, max_score):
    """
    pred:样本的Y=1的预测概率值
    expn:拆率翻倍分数
    intv:基准分
    """
    min_proba, max_proba = min(pred_list), max(pred_list)
    exnp = (max_score - min_score) * np.log(2) / (np.log((1-min_proba) / min_proba) - np.log((1-max_proba) / max_proba))
    exnp = int(exnp)
    intv = int(np.log((1-min_proba) / min_proba) * exnp / np.log(2) - max_score)
    
    return exnp, intv

def ks_auc(data, target, cal_col, by=None, ascending=True):
    """
    target: data['target']  ，Y标签列
    cal_col : data['cal_col']   ，要计算KS、AUC的列
    by    : 聚合的维度
    """

    fpr, tpr, threshold = metrics.roc_curve(data[target], data[cal_col])
    ks = max(abs(tpr - fpr))
    auc = max(metrics.auc(fpr, tpr), metrics.auc(tpr, fpr))
    ks_auc_df = pd.DataFrame()
    total_df = pd.DataFrame({ 
        'cal_col': [cal_col], 
        by: ['Total'],
        '总样本数': [data.shape[0]],
        '坏样本数': [data[target].sum()],
        'BadRate': [data[target].mean()], 
        'ks': [ks], 
        'auc': [auc],
        '<=1%  Lift': [data[data[cal_col] <= data[cal_col].quantile(0.01)][target].mean()/data[target].mean()],
        '<=5%  Lift': [data[data[cal_col] <= data[cal_col].quantile(0.05)][target].mean()/data[target].mean()],
        '<=10% Lift': [data[data[cal_col] <= data[cal_col].quantile(0.10)][target].mean()/data[target].mean()],
        '>=90% Lift': [data[data[cal_col] >= data[cal_col].quantile(0.90)][target].mean()/data[target].mean()],
        '>=95% Lift': [data[data[cal_col] >= data[cal_col].quantile(0.95)][target].mean()/data[target].mean()],
        '>=99% Lift': [data[data[cal_col] >= data[cal_col].quantile(0.99)][target].mean()/data[target].mean()]
    })
    if by is not None:
        # 计算KS AUC
        by_list = data[[by]].sort_values(by=by, ascending=ascending)[by].unique() #先排序再取unique
        for i in by_list:
            tmp = data[data[by] == i]
            fpr, tpr, threshold = metrics.roc_curve(tmp[target], tmp[cal_col])
            ks = max(abs(tpr - fpr))
            auc = max(metrics.auc(fpr, tpr), metrics.auc(tpr, fpr))
            tmp_df = pd.DataFrame({
                'cal_col': [cal_col],
                by: [i], 
                '总样本数': [tmp.shape[0]],
                '坏样本数': [tmp[target].sum()],
                'BadRate': [tmp[target].mean()], 
                'ks': [ks], 
                'auc': [auc],
                '<=1%  Lift': [tmp[tmp[cal_col] <= tmp[cal_col].quantile(0.01)][target].mean()/tmp[target].mean()],
                '<=5%  Lift': [tmp[tmp[cal_col] <= tmp[cal_col].quantile(0.05)][target].mean()/tmp[target].mean()],
                '<=10% Lift': [tmp[tmp[cal_col] <= tmp[cal_col].quantile(0.10)][target].mean()/tmp[target].mean()],
                '>=90% Lift': [tmp[tmp[cal_col] >= tmp[cal_col].quantile(0.90)][target].mean()/tmp[target].mean()],
                '>=95% Lift': [tmp[tmp[cal_col] >= tmp[cal_col].quantile(0.95)][target].mean()/tmp[target].mean()],
                '>=99% Lift': [tmp[tmp[cal_col] >= tmp[cal_col].quantile(0.99)][target].mean()/tmp[target].mean()]
            })
            ks_auc_df = pd.concat([ks_auc_df, tmp_df], axis=0)
        ks_auc_df = pd.concat([ks_auc_df, total_df], axis=0)

    else:
        ks_auc_df = total_df
    
    return ks_auc_df 


def ks_auc_V2(data, target, cal_col, by=None, by_order=None):
    """
    target: data['target']  ，Y标签列
    cal_col : data['cal_col']   ，要计算KS、AUC的列
    by    : 聚合维度
            - 字符串：按单列聚合，如 'dataset'
            - 列表  ：按多列组合聚合，如 ['product_no','month']
                      表示遍历每个 product_no 的每个 month，逐个组合计算KS/AUC
    by_order : 只作用在 by 的最后一列（多列时即最细粒度那列，如 month），支持三种输入：
               - True ：升序排列
               - False：降序排列
               - list ：先按列表顺序，数据中存在但未列出的枚举值按升序补在其后
               - None ：升序（默认）
               Total 行始终排在最后，不受 by_order 影响
    """
    # 统一成列表，兼容 by 传字符串或列表
    by_cols = [by] if isinstance(by, str) else list(by) if by is not None else []

    def calc_row(sub, label_dict):
        """对给定子集计算KS、AUC及各类Lift，返回单行DataFrame"""
        fpr, tpr, _ = metrics.roc_curve(sub[target], sub[cal_col])
        ks = max(abs(tpr - fpr))
        auc = max(metrics.auc(fpr, tpr), metrics.auc(tpr, fpr))
        base_rate = sub[target].mean()
        score = sub[cal_col]
        return pd.DataFrame([{
            'cal_col': cal_col,
            **label_dict,
            '总样本数': sub.shape[0],
            '坏样本数': sub[target].sum(),
            'BadRate': base_rate,
            'ks': ks,
            'auc': auc,
            '<=1%  Lift': sub[sub[cal_col] <= score.quantile(0.01)][target].mean() / base_rate,
            '<=5%  Lift': sub[sub[cal_col] <= score.quantile(0.05)][target].mean() / base_rate,
            '<=10% Lift': sub[sub[cal_col] <= score.quantile(0.10)][target].mean() / base_rate,
            '>=90% Lift': sub[sub[cal_col] >= score.quantile(0.90)][target].mean() / base_rate,
            '>=95% Lift': sub[sub[cal_col] >= score.quantile(0.95)][target].mean() / base_rate,
            '>=99% Lift': sub[sub[cal_col] >= score.quantile(0.99)][target].mean() / base_rate
        }])

    def order_values(vals, order):
        """按order对枚举值排序，未列出的值默认升序补在其后"""
        vals = list(dict.fromkeys(vals))  # 去重且保持原有顺序
        if order is None or order is True:
            return sorted(vals)
        if order is False:
            return sorted(vals, reverse=True)
        if isinstance(order, (list, tuple)):
            exist_set = set(vals)
            listed = list(dict.fromkeys(v for v in order if v in exist_set))
            return listed + sorted(v for v in vals if v not in set(listed))
        raise ValueError("by_order 只能是 True(升序)、False(降序) 或 list")

    total_df = calc_row(data, {col: 'Total' for col in by_cols})

    if by_cols:
        # 遍历所有by组合（单列即原有逻辑，多列即组合遍历）
        rows = []
        for key, sub in data.groupby(by_cols, sort=False, observed=True):
            key_vals = key if isinstance(key, tuple) else (key,)  # 单列时部分pandas版本返回元组，统一处理
            rows.append(calc_row(sub, dict(zip(by_cols, key_vals))))
        ks_auc_df = pd.concat(rows, axis=0, ignore_index=True)
        # 排序：前面的by列升序，最后一列按by_order
        for i, col in enumerate(by_cols):
            order = by_order if i == len(by_cols) - 1 else True
            # 剔除Total再建序，避免str与int混排报错；不在categories中的值排序时自动落到末尾
            vals = [v for v in ks_auc_df[col].unique() if v != 'Total']
            ks_auc_df[col] = pd.Categorical(
                ks_auc_df[col],
                categories=order_values(vals, order),
                ordered=True
            )
        ks_auc_df = ks_auc_df.sort_values(by=by_cols, ignore_index=True)
        ks_auc_df = pd.concat([ks_auc_df, total_df], axis=0, ignore_index=True)
    else:
        ks_auc_df = total_df

    return ks_auc_df


def ks_auc_pivot(ks_auc_df, by_col, metrics=None, by_order=None, include_total=False):
    """
    将ks_auc函数的输出转换为二维透视表

    行索引 = cal_col
    列索引 = MultiIndex(metric, by_value)
    值 = 对应指标的数值

    :param ks_auc_df: ks_auc函数返回的DataFrame
    :param by_col: 聚合维度列名（如 'month'、'dataset'）
    :param metrics: 要展示的指标列表，默认 ['ks', 'auc']
    :param by_order: by值的展示顺序，支持三种形式：
                     - 1：升序排列
                     - 0：降序排列
                     - list：按列表中的顺序排列（如 ['tr','te','oot']）
                     - None：按数据中出现的顺序（默认）
    :param include_total: 是否包含Total行，默认False
    :return: 透视后的DataFrame
    """
    if metrics is None:
        metrics = ['ks', 'auc']

    df = ks_auc_df.copy()
    if not include_total:
        df = df[df[by_col] != 'Total']

    # 对每个指标分别透视，再用MultiIndex列合并
    pivot_dict = {}
    for metric in metrics:
        pivot_dict[metric] = df.pivot(index='cal_col', columns=by_col, values=metric)

    result = pd.concat(pivot_dict, axis=1)
    result.columns.names = ['metric', by_col]

    # 按指定方式重排列
    if by_order is not None:
        unique_vals = list(df[by_col].unique())
        # 先排除Total，单独处理其位置
        non_total_vals = [v for v in unique_vals if v != 'Total']
        if by_order == 1:
            # 升序
            ordered_cols = sorted(non_total_vals)
        elif by_order == 0:
            # 降序
            ordered_cols = sorted(non_total_vals, reverse=True)
        elif isinstance(by_order, list):
            # 按列表顺序，只保留存在的值
            ordered_cols = [c for c in by_order if c in non_total_vals]
        else:
            raise ValueError("by_order 只能是 1(升序)、0(降序) 或 list")
        # include_total=True时，Total放到第一列
        if include_total and 'Total' in unique_vals:
            ordered_cols.insert(0, 'Total')
        result = result.reindex(columns=ordered_cols, level=by_col)
    else:
        # by_order为None时，若include_total=True，把Total移到第一列
        if include_total and 'Total' in result.columns.get_level_values(by_col):
            cols = list(result.columns.get_level_values(by_col).unique())
            cols = ['Total'] + [c for c in cols if c != 'Total']
            result = result.reindex(columns=cols, level=by_col)

    return result


# =====建模输出=====
def process_params(best_params):
    """
    处理参数搜索结果
    """
    best_params['bagging_freq'] = int(best_params['bagging_freq'])
    best_params['lambda_l1']    = int(best_params['lambda_l1'])
    best_params['lambda_l2']    = int(best_params['lambda_l2'])
    best_params['max_bin']      = int(best_params['max_bin'])
    best_params['max_depth']    = int(best_params['max_depth'])
    best_params['random_state'] = int(best_params['random_state'])
    best_params['min_data_in_leaf'] = int(best_params['min_data_in_leaf'])
    fixed_param = {
                'objective': 'binary',
                'metric': 'auc',
                'num_leaves': pow(2, best_params['max_depth']),
                'verbosity': -1
                }
    best_params.update(fixed_param)
    final_params = best_params
    return final_params

def calculate_cv(ks_auc_df, cols):
    cv_dict = {}
    for col in cols:
        mean = ks_auc_df[col].mean()
        std = ks_auc_df[col].std()
        cv = std / mean
        cv_dict[col] = cv
    print(cols, "的变异系数为：")
    return pd.DataFrame([cv_dict])

def plot_ks_auc(df, target, plot_name, plot_col='score', if_score=True, save_path=None):
    """
    plot_col:根据概率proba或分数score画图
    if_score:是否是分数（越大越好），如果是概率，则是越小越好，反序
    save_path: 图片保存路径，None则只展示不写入文件
    """
    import matplotlib.pyplot as plt
    import numpy as np
    from sklearn.metrics import roc_curve, auc

    y_true = df[target]
    y_pred = df[plot_col]
    fpr, tpr, thresholds = roc_curve(y_true, y_pred)

    auc_value = max(auc(fpr, tpr), auc(tpr, fpr))

    # 计算KS曲线
    if if_score:
        sorted_idx = np.argsort(y_pred)
    else:
        sorted_idx = np.argsort(y_pred)[::-1]
    sorted_pre = y_pred.iloc[sorted_idx]
    sorted_target = y_true.iloc[sorted_idx]

    cum_bad = np.cumsum(sorted_target) / np.sum(sorted_target)
    cum_good = np.cumsum(1 - sorted_target) / np.sum(1 - sorted_target)
    cum_total = np.cumsum(np.ones_like(sorted_target)) / len(sorted_target)
    ks_values = np.abs(cum_bad - cum_good)

    max_ks = max(abs(tpr - fpr))
    max_ks_idx = np.argmax(ks_values)

    # 绘制KS
    fig, (ax_ks, ax_roc) = plt.subplots(1, 2, figsize=(12, 5))

    ax_ks.plot(cum_total, cum_bad, label='Bad', color='green', linewidth=2)
    ax_ks.plot(cum_total, cum_good, label='Good', color='blue', linewidth=2)
    ax_ks.plot(cum_total, ks_values, label='KS', color='red', linewidth=2)
    ax_ks.plot([cum_total[max_ks_idx], cum_total[max_ks_idx]], [0, max_ks],
               color='red', linestyle='-.', linewidth=2)

    ax_ks.annotate('Bad', xy=(max(cum_total)*(1/4), max(cum_bad)*(3/4)), fontsize=12)
    ax_ks.annotate('Good', xy=(max(cum_total)*(3/4), max(cum_good)*(3/4)), fontsize=12)
    ax_ks.annotate(f'KS: {max_ks:.4f}', xy=(cum_total[max_ks_idx], max_ks),
                   xytext=(cum_total[max_ks_idx]+max(cum_total)/20, max_ks+max(cum_total)/20),
                   fontsize=12, color='red')
    ax_ks.set_title(f'{plot_name} - KS Curve')
    ax_ks.set_xlabel('% of population')
    ax_ks.set_ylabel('% of total Good/Bad')

    ax_ks.legend()
    ax_ks.grid(True, linestyle='-.', alpha=0.7)

    # 绘制ROC
    if if_score:
        ax_roc.plot(tpr, fpr, label=f'ROC Curve', color='blue', linewidth=2)
        ax_roc.plot([0, 1], [0, 1], 'r--', linewidth=2)
        ax_roc.annotate(f'AUC: {auc_value:.4f}', xy=(0.5, 0.5), fontsize=12)
        ax_roc.fill_between(tpr, fpr, color='blue', alpha=0.2)
        ax_roc.set_xlabel('TPR')
        ax_roc.set_ylabel('FPR')
    else:
        ax_roc.plot(fpr, tpr, label=f'ROC Curve', color='blue', linewidth=2)
        ax_roc.plot([0, 1], [0, 1], 'r--', linewidth=2)
        ax_roc.annotate(f'AUC: {auc_value:.4f}', xy=(0.5, 0.5), fontsize=12)
        ax_roc.fill_between(fpr, tpr, color='blue', alpha=0.2)
        ax_roc.set_xlabel('FPR')
        ax_roc.set_ylabel('TPR')
    ax_roc.set_title(f'{plot_name} - ROC Curve')

    ax_roc.legend()
    ax_roc.grid(True, linestyle='-.', alpha=0.7)

    plt.tight_layout()

    # 【先保存，再展示！】顺序不能颠倒
    if save_path is not None:
        plt.savefig(save_path, dpi=250, bbox_inches="tight")
        print(f'图片已保存：{save_path}')
        
    plt.show()
    plt.close()

    
# =====IV plot格式化=====
def format_woebin_figure(fig, var_name=None):
    """woebin_plot 图格式化：x轴小数美化 / 标题居中 / missing折线断开（修复x轴标签消失）"""
    import re, numpy as np

    axes = fig.axes
    if len(axes) < 2:
        return fig
    ax_bar, ax_line = axes[0], axes[1]

    # 1. 标题居中 + IV 格式化
    old_title = ax_bar.get_title()
    iv_match = re.search(r'$iv\s*:\s*([0-9.]+)$', old_title)
    iv_str = iv_match.group(1) if iv_match else 'N/A'
    display_name = var_name if var_name else (old_title.split()[0] if old_title else '')
    try:
        new_title = f"{display_name}  (IV: {float(iv_str):.2f})" if iv_match else display_name
    except:
        new_title = display_name
    ax_bar.set_title(new_title, loc='center', fontsize=13, fontweight='bold', pad=12)

    # 不再用 get_xticklabels（未渲染时为空），直接从 bars 的数据里拿 tick 标签
    def _fmt_bin_label(s):
        s = str(s).strip()
        if s.lower().startswith('miss'):
            return 'missing'
        def _num(m):
            try:
                v = float(m.group(0))
                return f"{v:.2f}" if not np.isinf(v) else m.group(0)
            except:
                return m.group(0)
        s = re.sub(r'-?\d+\.\d+', _num, s)
        return s.replace('-inf', '-∞').replace('inf', '+∞')

    # 从柱状图的 patches / children 里拿原始 x 标签（scorecardpy 会把 bin 名写在 xticklabels 的"预注册文本"里，
    # 但更稳的方式是先强制 draw 一次（savefig 前做不影响性能），再拿实际渲染后的标签）
    fig.canvas.draw()

    old_labels_raw = [t.get_text() for t in ax_bar.get_xticklabels()]
    # 如果拿不到（还是空），从 bins 推断：xticks 的数量 == bar 的数量，
    # 直接用 0,1,.. 的位置占位，不会再出现空字符串清空
    if any(not l for l in old_labels_raw):
        # 回退：用位置编号当占位，避免全空
        n = len(ax_bar.patches) // 2 if len(ax_bar.patches) >= 2 else len(old_labels_raw)
        old_labels_raw = [str(i) for i in range(max(n, len(old_labels_raw)))]
    old_ticks = list(ax_bar.get_xticks())
    new_labels = [_fmt_bin_label(l) for l in old_labels_raw]

    ax_bar.set_xticks(old_ticks)
    ax_bar.set_xticklabels(new_labels, ha='center', fontsize=9)

    # 3. missing 箱折线断开（同前）
    line_objs = [l for l in ax_line.get_lines() if l.get_linestyle() not in ('', 'None')]
    if line_objs and len(new_labels) >= 2 and new_labels[0] == 'missing':
        line = line_objs[0]
        xs = list(line.get_xdata())
        ys = list(line.get_ydata())
        if len(ys) >= 2:
            xs_nan = sorted(set(xs + [xs[0] + 0.5]))
            ys_nan = []
            for x in xs_nan:
                if x in xs:
                    ys_nan.append(ys[xs.index(x)])
                else:
                    ys_nan.append(np.nan)
            line.set_data(xs_nan, ys_nan)

    if ax_bar.get_legend():
        ax_bar.legend(loc='upper right', frameon=True, fontsize=10)
    fig.tight_layout()
    return fig    
    
#=============生成bins=============
def rapid_gen_bins(base_data, q, cal_col):
    """
    基于指定列生成等频分箱边界（自动处理重复分箱、极值覆盖）
    Parameters
    ----------
    base_data : pd.DataFrame 包含待分箱列的原始数据集
    q   : int                期望的等频分箱数量
    cal_col : str                用于生成分箱边界的数值列名
    
    Returns
    -------
    bins: list 分箱边界列表（首尾为-inf/+inf，覆盖所有数值）
    """
    # 步骤1：提取非空值，做qcut等频分箱并获取分箱边界
    non_null_data = base_data[cal_col].dropna()
    qcut_result = pd.qcut(non_null_data, q=q, duplicates='drop')
    bins = sorted({interval.left for interval in qcut_result.cat.categories} | 
                  {interval.right for interval in qcut_result.cat.categories})
    # 步骤2：替换边界为-inf/+inf（覆盖所有数值范围），避免极值漏分
    bins[0] = -np.inf
    bins[-1] = np.inf
    return bins

# 分数分布
def rapid_bin(data, target=None, cal_col='score', bins=None):
    """
    数值特征分箱后统计分布（支持基础统计/风控指标统计）
    
    Parameters
    ----------
    data   : pd.DataFrame 包含待分箱列、目标变量列的原始数据集
    target : str,      optional 目标变量列名（0/1取值），None时仅返回基础统计，默认None
    cal_col    : str,      optional 需分箱的数值列名，默认'score'
    bins   : int/list, optional 分箱规则：整数=等宽分箱数；列表=自定义分箱区间，默认None
    
    Returns
    -------
    pd.DataFrame
        target=None：返回[分箱列, 分箱区间, 样本数, 占比]
        target指定：新增[好坏样本数、坏样本率、累计好坏样本、TPR/FPR、Lift]等风控指标
    """
    new_col_name = 'bins'
    data[new_col_name] = pd.cut(data[cal_col], bins=bins, include_lowest=True)
    data[new_col_name] = data[new_col_name].cat.add_categories('missing').fillna('missing')
    if target is None:
        result = pd.DataFrame({
            new_col_name: data.groupby(new_col_name)[cal_col].count().index,
            'total': data.groupby(new_col_name)[new_col_name].count().values,
        })
        result['cal_col'] = cal_col
        result['pct'] = result['total']/result['total'].sum()
        result = result[['cal_col', new_col_name, 'total', 'pct']]
    else:
        data = data.sort_values(by=cal_col, ascending=False)
        result = pd.DataFrame({
            new_col_name: data.groupby(new_col_name)[cal_col].count().index,
            'total': data.groupby(new_col_name)[new_col_name].count().values,
            'bad': data.groupby(new_col_name)[target].sum().values,
            'good': data.groupby(new_col_name)[target].count().values - data.groupby(new_col_name)[target].sum().values
        })
        result['cal_col'] = cal_col
        result['bad_cum'] = np.cumsum(result['bad'])
        result['good_cum'] = np.cumsum(result['good'])
        result['pct'] = result['total']/result['total'].sum()
        result['bad_rate'] = result['bad']/result['total']
        result['tpr'] = result['bad_cum']/result['bad'].sum()
        result['fpr'] = result['good_cum']/result['good'].sum()
        result['ks'] = result['tpr'] - result['fpr']
        result['bin_lift'] = result['bad_rate']/(result['bad'].sum()/result['total'].sum())
        result['lift_cum'] = (result['bad_cum']/(result['bad_cum']+result['good_cum']))/(result['bad'].sum()/result['total'].sum())
        result['woe'] = np.log((result['bad']/result['bad'].sum())/(result['good']/result['good'].sum()))
        result['bin_iv'] = (result['bad']/result['bad'].sum() - result['good']/result['good'].sum())*result['woe']
        result['iv'] = result['bin_iv'].sum()
        result['rank'] = result['bin_lift'].rank(method='min', na_option='keep').astype('Int64').apply(lambda rank: '='*int(min(rank, 100)) if pd.notna(rank) else float('nan'))
        result = result[['cal_col', new_col_name, 'total', 'pct', 'good', 'bad', 'bad_rate', 'good_cum', 'bad_cum', 'tpr', 'fpr', 'bin_lift', 'lift_cum', 'rank']]
    return result

def rapid_bin_psi(base_result, test_result):
    """
    计算base和test分箱的PSI（群体稳定性指标），返回包含分箱PSI和总PSI的DataFrame
    Parameters：
    ----------
        base_result: 基准数据集（DataFrame），需包含['cal_col', 'bins', 'total', 'pct']列
        test_result: 测试数据集（DataFrame），需包含['cal_col', 'bins', 'total', 'pct']列
        
    Return：
    ----------
        result_df: 包含分箱、base占比、test占比、单箱PSI的DataFrame，最后一行是总PSI
    """
    # 1. 合并base和test的分箱占比（外连接，确保所有分箱都被包含）
    base_result = base_result[['cal_col', 'bins', 'total', 'pct']].rename(columns={'total': 'base_total', 'pct': 'base_pct'})
    test_result = test_result[['cal_col', 'bins', 'total', 'pct']].rename(columns={'total': 'test_total', 'pct': 'test_pct'})
    merged = pd.merge(base_result, test_result, on=['cal_col', 'bins'], how='outer')
    # 2. 处理0值（避免对数计算报错，替换为极小值）
    merged['base_pct'] = merged['base_pct'].replace(0, 1/base_result['base_total'].sum())
    merged['test_pct'] = merged['test_pct'].replace(0, 1/test_result['test_total'].sum())
    
    # 3. 计算单箱PSI
    merged['bins_psi'] = (merged['test_pct'] - merged['base_pct']) * np.log(merged['test_pct'] / merged['base_pct'])
    merged['total_psi'] = merged['bins_psi'].sum()
    return merged

def calc_score(pred, expn, offset):
    """
    pred:样本的Y=1的预测概率值
    expn:坏率翻倍分数
    offset:基准分
    """
    score = int(np.log((1-pred)/pred)*expn/np.log(2)-offset)
    return score

def generate_para_dict(final_params, model, final_early_stopping_rounds):
    # LightGBM参数中英文对照表
    param_dict_data = {
        '参数': [
            'learning_rate',
            'max_depth',
            'num_leaves',
            'min_data_in_leaf',
            'bagging_freq',
            'bagging_fraction',
            'feature_fraction',
            'lambda_l1',
            'lambda_l2',
            'num_iterations',
            'early_stopping_round',
            'random_state'
        ],
        '参数含义': [
            '学习率',
            '树最大深度',
            '一棵树的叶节点个数',
            '叶节点最小样本量',
            'bagging系数',
            '每次迭代的抽样比例',
            '每次迭代的特征比例',
            'L1正则',
            'L2正则',
            '最终迭代次数',
            '提前终止轮数',
            '随机种子'
        ]
    }

    # 创建参数对照表DataFrame
    param_dict = pd.DataFrame(param_dict_data)
    result     = pd.DataFrame(final_params, index=[0]).T.reset_index()
    result     = result.rename(columns={'index': '参数', 0: '参数值'})
    tmp_dict   = {'num_iterations': model.best_iteration, 
                  'early_stopping_round': final_early_stopping_rounds}
    tmp_result = pd.DataFrame(tmp_dict, index=[0]).T.reset_index()
    tmp_result = tmp_result.rename(columns={'index': '参数', 0: '参数值'})
    result = pd.concat([result, tmp_result], axis=0)
    result = pd.merge(result, param_dict, on='参数', how='left')
    result = result[result['参数含义'].notnull()]
    result = result[['参数', '参数含义', '参数值']]
    print("合并后的DataFrame：")
    return result

def rapid_gen_bins_dengju(base_data, q, cal_col):
    """
    基于指定列生成等距分箱边界（自动处理重复分箱、极值覆盖）
    Parameters
    ----------
    base_data : pd.DataFrame 包含待分箱列的原始数据集
    q   : int                期望的等距分箱数量
    cal_col : str                用于生成分箱边界的数值列名
    
    Returns
    -------
    bins: list 分箱边界列表（首尾为-inf/+inf，覆盖所有数值）
    """
    # 步骤1：计算等距分箱边界
    min_score = int(np.floor(base_data[cal_col].min()))
    max_score = int(np.ceil(base_data[cal_col].max()))
    
    bin_edges = np.linspace(min_score, max_score, q+1)
    bin_edges = bin_edges.astype('int')
    bin_edges = np.unique(bin_edges)
    
    qcut_result = pd.cut(base_data[cal_col], bins=bin_edges, include_lowest=True, duplicates='drop')
    bins = sorted({interval.left for interval in qcut_result.cat.categories} | 
                  {interval.right for interval in qcut_result.cat.categories})
    
    # 步骤2：替换边界为-inf/+inf（覆盖所有数值范围），避免极值漏分
    bins[0] = -np.inf
    bins[-1] = np.inf
    return bins

def rapid_gen_bins_xifen(base_data, q, cal_col):
    """
    qcut的基础上，对第一箱每1%划分一箱
    """
    # 步骤1：提取非空值，做qcut等频分箱并获取分箱边界
    non_null_data1 = base_data[base_data[cal_col] <= base_data[cal_col].quantile(0.05)][cal_col]
    non_null_data2 = base_data[~(base_data[cal_col] <= base_data[cal_col].quantile(0.05))][cal_col]
    
    qcut_result1 = pd.qcut(non_null_data1, q=5, duplicates='drop')
    qcut_result2 = pd.qcut(non_null_data2, q=q, duplicates='drop')
    
    bins1 = sorted({interval.left for interval in qcut_result1.cat.categories} | 
                   {interval.right for interval in qcut_result1.cat.categories})
    
    bins2 = sorted({interval.left for interval in qcut_result2.cat.categories} | 
                   {interval.right for interval in qcut_result2.cat.categories})
    # 步骤2：替换边界为-inf/+inf（覆盖所有数值范围），避免极值漏分
    if bins2:
        del bins2[0]
    bins = bins1 + bins2
    bins[0] = -np.inf
    bins[-1] = np.inf
    return bins

# ====== 手动调整IV的woebin分箱 =======
def adjust_woebin(df, var, target, bin_num_limit=4, count_distr_limit=0.02, breaks_list = {}):

    df_sub = df[df[target].isin([0, 1])][[var, target]]
    try:
        binning = sc.woebin(
            df_sub,
            y=target,
            bin_num_limit=bin_num_limit,
            count_distr_limit=count_distr_limit,
            breaks_list=breaks_list
        )
        binning_df = binning[var].copy()
        return binning_df
    except Exception as e:
        print(f"【{var}】分箱报错！异常信息：{e}")
        return pd.DataFrame()
    
    
# 分数根据by字段的滚动PSI
def calc_rolling_psi(base_data, test_data, cal_col, q, target, pair_label):
    bins = rapid_gen_bins(base_data, q, cal_col=cal_col)
    base_result = rapid_bin(base_data, target=target, cal_col=cal_col, bins=bins)
    test_result = rapid_bin(test_data, target=target, cal_col=cal_col, bins=bins)
    tmp_psi_info = rapid_bin_psi(base_result, test_result)

    tmp_psi_result = tmp_psi_info.drop_duplicates(subset=['cal_col','total_psi'])
    tmp_psi_result = tmp_psi_result[['cal_col', 'total_psi']]
    tmp_psi_info = tmp_psi_info[['cal_col', 'bins', 'base_total', 'base_pct', 'test_total', 'test_pct','bins_psi', 'total_psi']]
    
    tmp_psi_result['base_test'] = pair_label
    tmp_psi_info['base_test'] = pair_label

    # 函数内部固定最终输出列顺序
    out_psi_result = tmp_psi_result[['cal_col','base_test', 'total_psi']]
    out_psi_info = tmp_psi_info[['cal_col','base_test', 'bins', 'base_total', 'base_pct',
                                 'test_total', 'test_pct','bins_psi', 'total_psi']]
    return out_psi_result, out_psi_info

# 入模变量的PSI分布
def psi_describe(psi_df, bins):
    #unique_psi = psi_result #psi_df[['variable', 'psi']].drop_duplicates(subset='variable', keep='first').copy()
    unique_psi = psi_df[['variable', 'psi']].drop_duplicates(subset='variable', keep='first').copy()
    # 2. 等距分箱:划分0-0.6区间，步长0.05（区间为左包含,0.6的右边界）
    # 3. 对psi值分箱并统计每个区间的指标个数
    unique_psi['psi_bin'] = pd.cut(unique_psi['psi'], bins=bins
                                   #, include_lowest=True #True 左闭右开
                                  )
    bin_counts = unique_psi['psi_bin'].value_counts().sort_index().reset_index()
    bin_counts.columns = ['psi区间', '指标个数']
    
    # 4. 计算累计个数和累计占比
    total = bin_counts['指标个数'].sum()
    bin_counts['个数占比'] = bin_counts['指标个数']/total
    bin_counts['累计个数'] = bin_counts['指标个数'].cumsum()
    bin_counts['累计占比'] = bin_counts['累计个数'] / total
    
    # 最终结果
    result_df = bin_counts
    return result_df

def write_excel_sheet(df, file_path, sheet_name):
    """
    追加写入sheet，存在则覆盖
    file_path: excel文件路径
    sheet_name: 工作表名称
    df: 需要写入的DataFrame
    """
    if df is None or df.empty:
        print(f"警告：[{sheet_name}] 数据为空，跳过写入")
        return
    with pd.ExcelWriter(file_path, engine="openpyxl", mode="a", if_sheet_exists="replace") as writer:
        df.to_excel(writer, sheet_name=sheet_name, index=False)
    print(f'已写入 Sheet [{sheet_name}], 共 {len(df)} 条记录')
