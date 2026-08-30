---
name: math-canvas-knowledge-indexer
description: 考研数学知识点精准定位与 Canvas 深度穿透检索系统。根据用户输入的数学知识点、题型特征或考点名称，通过 Base 知识池（今日复习.base）秒级过滤并锁定专属 Canvas，再通过 Canvas 深度解析脚本穿透提取内部真实思维模型、1-5 步背诵卡片、讲义小标题与关联母题。用于快速查找数学知识点、溯源 Canvas 画布和构建复习网络。
disable-model-invocation: true
---

# 考研数学知识点检索与 Canvas 深度穿透系统

## 概述

本 Skill 提供基于 **“知识点 $\to$ Base 靶心收敛 $\to$ Canvas 深度穿透 $\to$ 结构化全景呈现”** 的精准知识检索工作流。避免低效、高噪声的全库模糊文本搜索，利用结构化的 `.base` 索引池与 `.canvas` 视觉网络，秒级直达知识点核心卡片与母题。

---

## 核心工作流程

```mermaid
flowchart LR
    Step1["1. 接收知识点/题型特征"] --> Step2["2. query_base 查询今日复习.base<br>锁定目标 Canvas 路径"]
    Step2 --> Step3["3. 脚本穿透提取 Canvas 真实内容<br>(思维模型/背诵卡片/讲义锚点)"]
    Step3 --> Step4["4. 结构化呈现知识全景"]
```

---

### 第一步：查询 Base 知识池锁定目标 Canvas

使用 `base-content-matcher` 的 `query_base.py` 脚本，从 `【考研】复习：今日复习.base` 导出全部结构化命名的 Canvas 列表：

```powershell
C:\Users\19834\AppData\Local\Programs\Python\Python312\python.exe -X utf8 `
  "E:\Flix Windows\.windsurf\skills\base-content-matcher\scripts\query_base.py" `
  --base "E:\Flix Windows\资料库\A4专题研究\B12考研数学\00_index\【考研】复习：今日复习.base" `
  --view "普通canvas" `
  --engine python
```

#### 匹配规则：
- 结合输入的知识点主题，在导出的 Canvas 名称中进行语义和前缀匹配（如：输入“假设检验”，精准匹配 `【考研数学】概率论联系：参数估计与假设检验：判断0假设` 或 `置信区间`）；
- 锁定 1~2 个最核心的 `.canvas` 文件绝对路径。

---

### 第二步：Canvas 真实内容深度穿透提取

锁定 Canvas 绝对路径后，严禁臆测内容，必须调用底层提取脚本读取 Canvas 结构与节点原文：

1. **提取 Canvas 全部节点与文本**（使用 `canvas-reader` 脚本）：
   ```powershell
   C:\Users\19834\AppData\Local\Programs\Python\Python312\python.exe `
     "E:\Flix Windows\.windsurf\skills\canvas-reader\scripts\read_canvas_original_text.py" `
     "<目标 Canvas 文件的绝对路径>"
   ```

2. **或定位 Canvas 指定节点/关联笔记锚点**（使用 `obsidian-markdown` 脚本）：
   ```powershell
   C:\Users\19834\AppData\Local\Programs\Python\Python312\python.exe `
     "E:\Flix Windows\.windsurf\skills\obsidian-markdown\scripts\locate_obsidian_target.py" `
     "[[Canvas文件名.canvas#节点ID]]"
   ```

---

### 第三步：结构化呈现知识点全景

提取完成后，按照以下固定结构向用户呈现检索结果：

```markdown
# 知识点定位：[知识点名称]

- **命中专属 Canvas**：`[[Canvas文件名.canvas]]`（附带点击链接）
- **命中外层方框（Group）**：**`【方框名称】`**（Group ID: `xxxxxx`）
- **所属专题模块**：[如：概率论与数理统计 / 高等数学·一元积分学]

---

### 1. 核心口诀与判别方式
- **一句话极简概括**：**[15字以内口诀]**
- **题目触发特征（判别方式）**：[看到什么条件/形态时启动此思路]

---

### 2. 1-5 步通用解题思路（背诵卡片）
1. **[第1步]**：...
2. **[第2步]**：...
3. **[第3步]**：...
4. **[第4步]**：...
5. **[第5步]**：...

---

### 3. 认知思维模型（若 Canvas 中包含）
- 【==类型==】：联结模型 / 判别模型
- 【==目的==】：...
- 【==输入==】：...
- 【==输出==】：...
- 【==映射==】：...

---

### 4. 关联讲义锚点与典型母题
- **讲义切片**：`[[讲义文件名#小标题]]`
- **典型代表题**：`[[题目文件名.md]]`
```

---

## 核心执行规则

1. **先查 Base，后读 Canvas**：严禁脱离 Base 盲目在全库做模糊文本搜索。必须先从 `今日复习.base` 收敛出 Canvas 候选，再精确解析目标 Canvas。
2. **真实提取，拒绝臆造**：Canvas 内容必须通过 Python 脚本真实读取输出，严格保留原节点的数学公式、双链小标题和卡片结构。
3. **闭环输出**：最终输出必须包含可点击的 Obsidian 双链（如 `[[xxx.canvas]]`、`[[xxx.md#小标题]]`），确保知识可回溯。
