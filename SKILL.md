---
name: math-canvas-knowledge-indexer
description: 考研数学知识导航与精准定位系统。根据数学知识点、题型特征、公式或近似记忆，同时定位最相关的 Canvas、Markdown 原文和本地视频；Canvas 精确到外层框→内层框→节点/引用位置，Markdown 精确到文件→小标题/块并给出简短内容概述，视频只按 E:\Flix Windows\资料库\视频 中的文件名导航；高相关时附带直接关联题目。
disable-model-invocation: true
---

# 考研数学知识导航：Canvas + Markdown + Video + 关联题目

## 一、核心定位

本 Skill 的默认目标不是替用户重新讲一遍知识，而是回答：

> **这个知识在我的资料库里应该去哪里看？**

默认提供三个主导航来源：

1. **Canvas**：定位“哪张 Canvas → 哪个框 → 哪个具体节点 / 引用位置”。
2. **Markdown**：定位“哪个 MD 文件 → 哪个小标题 / block”，并用 1～3 句话说明该部分讲什么。
3. **视频**：只在 `E:\Flix Windows\资料库\视频` 中按文件名定位最相关视频，告诉用户优先看哪个。

只有在高度相关时，再附加：

4. **关联题目 / 母题**：直接命中当前公式、知识点或题型的题目文件。

检索层内部仍可使用 Canvas 知识层、Canvas 引用 Markdown、转录讲义 Markdown 等多个来源，但最终默认输出必须以“导航位置”为中心，不把多路材料强行融合成一篇长篇知识总结。

总流程：

~~~text
用户问题
  ↓
理解检索意图 + 少量高价值查询扩展
  ↓
A. 今日复习.base → Canvas 候选 → 回读真实 Canvas → 定位 Group 层级与具体节点
B. Canvas 直接引用 MD + 转录讲义 MD → 精确文件 / Heading / Block → 回读原文
C. E:\Flix Windows\资料库\视频 → 仅按文件名匹配
D. 题目库 → 只保留高度相关的直接母题（可选）
  ↓
LLM 判断真正相关的少量结果
  ↓
输出“在哪里 → 哪个位置 → 这里讲什么”
~~~

---

## 二、固定数据源

### Canvas 知识池

Base：

E:\Flix Windows\资料库\A4专题研究\B12考研数学\00_index\【考研】复习：今日复习.base

Canvas 分支继续严格执行：先查 Base，后读 Canvas。

### 转录讲义正文

总目录：

E:\Flix Windows\资料库\A4专题研究\B12考研数学题目\讲义转录

正文检索只进入三个学科目录：

- 高等数学：
  E:\Flix Windows\资料库\A4专题研究\B12考研数学题目\讲义转录\10_高等数学
- 线性代数：
  E:\Flix Windows\资料库\A4专题研究\B12考研数学题目\讲义转录\20_线性代数
- 概率论：
  E:\Flix Windows\资料库\A4专题研究\B12考研数学题目\讲义转录\30_概率论

不要把 00_系统、90_转录质检、99_总索引 当作讲义正文搜索来源。

讲义转录 Markdown 是讲义原文层的事实来源；SQLite 只是可删除、可重建的派生搜索缓存。

### 转录讲义索引数据库

- 高数：E:\Flix Windows\_knowledge_search\math-lecture-calculus.sqlite3
- 线代：E:\Flix Windows\_knowledge_search\math-lecture-linear-algebra.sqlite3
- 概率：E:\Flix Windows\_knowledge_search\math-lecture-probability.sqlite3

### 本地视频目录

固定根目录：

E:\Flix Windows\资料库\视频

视频导航默认**只根据文件名匹配**。除非用户明确要求分析视频内容，否则不要为了找一个视频而转录、读取音轨或做全文语义分析。

### 关联题目根目录

E:\Flix Windows\资料库\A4专题研究\B12考研数学题目

关联题目是可选结果。只有题目正文、题型、公式或用户给出的具体表达与当前问题高度一致时才输出；不能因为标题中有一两个相同词就强行推荐。

---

## 三、第一步：理解用户真正要找什么

先判断用户是在找：

- 一个知识点或考点；
- 一个题型触发特征；
- 一个判断方法；
- 一个公式的正式条件；
- Canvas 中以前整理过的理解；
- 讲义中有没有更完整的说明；
- 某老师 / 某份讲义的原文；
- Canvas 与讲义之间是否存在知识缺口。

根据问题先理解数学语义，再生成 2～6 个高价值查询变体。查询扩展不能只围绕用户原句做近义改写，而要覆盖“同一数学关系在资料中可能出现的不同表述”。

可覆盖：

- 正式名称与口语表达；
- 同义概念、近义术语、教材常用表述；
- 常见简称 / 全称；
- 上位概念与下位概念；
- 同一方法对应的动作词 / 过程词，例如“投影”可能对应“消元、投影线、投影曲线、坐标面投影”；
- 同一对象在不同章节里的名称，例如“空间直线”也可能作为“空间曲线”的特例出现；
- 题面中常出现的结构描述；
- 用户可能记得不完整的近似表达。

### 禁止过度局限于字面词

不能因为用户说“直线投影”，就只搜索“直线投影 / 投影直线”。

必须先抽象出真正的数学意图，例如：

~~~text
直线在平面上的投影
→ 空间直线投影
→ 空间曲线在坐标面上的投影
→ 投影线 / 投影曲线
→ 消去垂直于投影面的变量
→ 坐标面投影 / 投影方程
~~~

再用其中少量高价值表达进行检索。

要求：

1. 原始查询必须保留，不能用扩展词替代用户原意；
2. 扩展要围绕同一数学语义，不得无边界泛化；
3. 首轮命中很少、只命中边缘内容、或与预期明显不符时，应主动进行一次“语义放宽检索”，而不是直接宣布未命中；
4. “未命中”只能在原始表达 + 合理语义扩展都检查过后再下结论；
5. 不要机械拆词，也不要生成大量宽泛关键词。

---

# 四、Canvas 通道

## 4.1 先查 Base

运行：

~~~powershell
C:\Users\19834\AppData\Local\Programs\Python\Python312\python.exe -X utf8 `
  "E:\Flix Windows\.windsurf\skills\base-content-matcher\scripts\query_base.py" `
  --base "E:\Flix Windows\资料库\A4专题研究\B12考研数学\00_index\【考研】复习：今日复习.base" `
  --view "普通canvas" `
  --engine python
~~~

不得跳过 Base 后直接全库模糊搜索 Canvas。

`query_base.py --engine python` 会先从 Base filter 中安全提取 `file.folder` 与 `file.ext` 约束，只扫描可能命中的目录和扩展名；如果 OR / NOT 等条件无法安全收敛，必须自动退回完整扫描，不能用性能优化换取漏召回。

## 4.2 从 Base 候选继续收敛

优先使用现有脚本：

~~~powershell
C:\Users\19834\AppData\Local\Programs\Python\Python312\python.exe -X utf8 `
  "E:\Flix Windows\.windsurf\skills\math-canvas-knowledge-indexer\scripts\rank_canvas_candidates.py" `
  --query "用户问题或核心知识点" `
  --expand "正式名称或高价值同义表达" `
  --expand "题面结构表达" `
  --top 5 `
  --verify-final 3 `
  --json
~~~

其中：

- `--base-engine` 默认为 `python`。对于 `skill-math-past-paper-cognitive-evaluator`，不要由 Main Agent 直接调用本脚本，而应通过其 `run_canvas_retrieval.py` 固定入口调用；该入口把 Python Canvas Base adapter 作为当前 Canvas 知识池的正式成员资格适配层，并记录 Base / adapter / ranker provenance；
- 查询先提取数学语义核心：像“解题方法 / 解题思路 / 方法和思路”这类尾部助手意图词不参与主相关性竞争；原始整句仍作为低权重上下文保留，不能丢失用户原意；
- `--expand` 可重复 2～6 次，只传高价值扩展，不机械拆词；程序内部还允许少量受控数学关系扩展，例如“直线/曲线 + 平面 + 投影”可补“空间曲线投影 / 坐标面投影 / 投影方程 / 消元”；其他关系扩展仍由当前 LLM 按第三节规则生成 `--expand`，不要假装程序已内置；
- 内置数学术语 canonicalization 只做窄义归一化，并保留原查询上下文；
- `00_index` Canvas 只作为 Router 提供路由提示，不参加最终答案 Canvas 竞争；
- 父 Canvas 中指向子 Canvas 的 file node 视为导航，不把子 Canvas 主题借给父 Canvas 当正文证据；
- Canvas 标题只在父级汇总时作为小幅先验；不得把标题复制成每个节点的正文证据，否则“标题碰巧相似”的大 Canvas 会虚增大量命中节点；
- Canvas 密度按“强相关物理节点 / 全部有效物理节点”计算；浅层 locator 与深层 Markdown 属于同一个 file node 时只计一次，不能重复抬高证据密度；
- RRF 只融合真实正分命中，0 分候选不得获得排名信用；
- Group 归属严格使用完整矩形包含，与 canvas-reader 规则一致；嵌套 Group 在排序证据中按外层 → 内层保留完整有意义层级，真正的“未命名组”标签不参与关键词加分；
- `--expand-canvases` 默认仍从 10 张开始，但粗排截止位仍很拥挤时会自适应扩大到 30～50 张再读取直接 Markdown 证据，避免正确 Canvas 因粗排第 11 名以后而失去翻盘机会；
- `--verify-final` 表示检索阶段“有界证据验证”的最大数量：Top1 明显领先时验证 1 个，接近时验证 2～3 个；这里只检查候选 Canvas 本体与最强的直接 Markdown 证据，避免递归穿透整张大型 Canvas 导致卡死。最终回答前仍必须按 4.3 回读真实 Canvas/来源。

通常锁定最核心的 1～2 个 Canvas。

## 4.3 回读真实 Canvas，并定位“在哪个框下面”

最终候选必须回到真实 Canvas，而不能只根据标题或搜索片段回答。

使用 canvas-reader 的 read_canvas_original_text.py 深度读取。

遇到具体 [[...]]、block ID、Canvas node ID 时，继续严格遵守 obsidian-markdown Skill，优先使用 locate_obsidian_target.py 精确定位。

Canvas 中引用的 Markdown 或图片需要继续穿透时，也必须读取真实来源。

### Canvas 定位输出的强制精度

对最终命中的知识节点 / file node / text node，必须根据 Canvas 真实几何关系判断它被哪些 Group 包裹。

Group 归属严格遵守 canvas-reader：

- 只有节点矩形**完整落在** Group 矩形内部，才视为正式属于该 Group；
- `partial_overlap` 不得说成“在这个框下面”；
- 如果存在嵌套 Group，必须保留完整父子层级；
- 输出顺序固定为：**最外层 Group → ... → 最内层 Group**；
- Group 有 label 时输出 label；无 label 时可写 `[未命名 Group <id>]`；
- 如果目标节点没有被任何 Group 正式包裹，必须明确写：`所在框：无，节点位于 Canvas 顶层`。

最终 Canvas 结果至少应包含：

1. Canvas 文件；
2. 所在框层级（若有）；
3. 具体位置：节点文字、Markdown Heading / block、或 file node 的 subpath；
4. 1～3 句话说明这里主要整理了什么。

示例：

~~~text
Canvas
[[xxx.canvas]]

所在框：
→ 外层框：多元函数积分学的预备知识
→ 内层框：叉乘公式

具体位置：
→ 叉乘几何意义
→ 叉乘的重要推论与应用

这里主要整理：
叉积的几何意义、模长，以及“叉积模 = 平行四边形面积”。
~~~

---

# 五、Markdown 通道

Markdown 结果的目标不是“把原文重新总结一遍”，而是精确回答：

> **哪个 MD 文件 → 哪个小标题 / block → 这里主要讲什么。**

Markdown 候选有两个优先来源：

1. **Canvas 直接引用的 Markdown**：优先检查最终命中 Canvas 的 file node、subpath、block ID；如果它本身就是当前知识点的核心原文，应直接作为 MD 结果。
2. **转录讲义 Markdown**：如果 Canvas 引用 MD 不足、用户明确问讲义，或需要补充原始课程内容，再搜索讲义转录库。

不要因为“MD”这一栏存在，就机械输出很多文件。默认保留最直接、最值得用户打开看的 1～3 个 Markdown 位置。

## 5.0 Canvas 引用 Markdown 优先

最终 Canvas 回读后，如果相关节点是 file node：

- 必须读取真实 Markdown 原文；
- 有 `subpath="#标题"` 时，直接把这个标题作为候选定位；
- 有 `subpath="#^block-id"` 时，定位到实际 block，并尽量同时给出它所属的最近小标题；
- 没有 subpath 时，从真实 Markdown 中定位最相关的小标题 / block，不能只输出整个文件名；
- 如果多个 Canvas 节点都指向同一 Markdown 的不同位置，只保留真正与当前问题相关的位置。

## 5.1 转录讲义检索

转录讲义检索直接复用 classified-link-knowledge-locator 的现有脚本，不重新造全文搜索器：

E:\Flix Windows\.windsurf\skills\classified-link-knowledge-locator\scripts\index_knowledge.py

E:\Flix Windows\.windsurf\skills\classified-link-knowledge-locator\scripts\search_knowledge.py

## 5.2 先判断学科

如果问题明确属于：

- 高等数学 → 只搜高数转录库；
- 线性代数 → 只搜线代转录库；
- 概率论与数理统计 → 只搜概率转录库。

如果无法可靠判断，或用户明确要求跨学科 / 跨讲义比较，再搜索多个学科库。

不要每次机械搜索三个数据库。

进入讲义库后，搜索表达必须遵守第三节的“语义放宽”原则。特别是讲义标题和小标题经常使用上位概念或教材术语，不能只用用户原句做一次精确 grep 就判定无结果。

例如：

~~~text
用户：直线在平面上的投影
首轮：直线投影 / 投影直线
放宽：空间曲线投影 / 投影线 / 投影曲线 / 坐标面投影 / 消去相应坐标 / 投影方程
~~~

如果首轮结果为空或明显偏题，至少进行一轮这种受控扩展后，才允许报告“讲义转录未命中”。

## 5.3 更新讲义索引

高数：

~~~powershell
C:\Users\19834\AppData\Local\Programs\Python\Python312\python.exe -X utf8 `
  "E:\Flix Windows\.windsurf\skills\classified-link-knowledge-locator\scripts\index_knowledge.py" `
  --root "E:\Flix Windows\资料库\A4专题研究\B12考研数学题目\讲义转录\10_高等数学" `
  --db "E:\Flix Windows\_knowledge_search\math-lecture-calculus.sqlite3" `
  --json
~~~

线代：

~~~powershell
C:\Users\19834\AppData\Local\Programs\Python\Python312\python.exe -X utf8 `
  "E:\Flix Windows\.windsurf\skills\classified-link-knowledge-locator\scripts\index_knowledge.py" `
  --root "E:\Flix Windows\资料库\A4专题研究\B12考研数学题目\讲义转录\20_线性代数" `
  --db "E:\Flix Windows\_knowledge_search\math-lecture-linear-algebra.sqlite3" `
  --json
~~~

概率：

~~~powershell
C:\Users\19834\AppData\Local\Programs\Python\Python312\python.exe -X utf8 `
  "E:\Flix Windows\.windsurf\skills\classified-link-knowledge-locator\scripts\index_knowledge.py" `
  --root "E:\Flix Windows\资料库\A4专题研究\B12考研数学题目\讲义转录\30_概率论" `
  --db "E:\Flix Windows\_knowledge_search\math-lecture-probability.sqlite3" `
  --json
~~~

索引是增量更新，不修改讲义 Markdown。

## 5.4 检索讲义候选

使用对应学科数据库：

~~~powershell
C:\Users\19834\AppData\Local\Programs\Python\Python312\python.exe -X utf8 `
  "E:\Flix Windows\.windsurf\skills\classified-link-knowledge-locator\scripts\search_knowledge.py" `
  --db "<对应学科数据库>" `
  --query "用户问题中的核心表达" `
  --expand "查询扩展1" `
  --expand "查询扩展2" `
  --top 30
~~~

该搜索器负责：

- 文件名精确匹配；
- FTS5 / BM25；
- 中文 trigram 模糊检索；
- chunk 级 RRF 融合；
- 同文档 Top chunk 支持度聚合后再做文档排序，避免只看单一片段。

当前没有 embedding 后端时，必须明确视为 semantic unavailable，不得把词法检索冒充语义向量搜索。

## 5.5 LLM 重排

对候选重新判断：

- 是否真正讨论同一个知识点；
- 是标题碰巧相似，还是正文确实相关；
- 是否包含用户缺少的条件、边界、例外、公式或例子；
- 是正文小节，还是只具有索引性质；
- 用户需要单一来源还是多个老师对照。

通常保留 3～8 个最相关讲义小节。

## 5.6 必须回读真实 Markdown

SQLite snippet 只负责召回。

最终回答前必须使用 DevSpace read 回读真实讲义 Markdown，重点检查：

- 讲义原文正文；
- source / source_pdf / source_pages / source_section；
- 相关公式、条件、备注和例题；
- 转录备注中的“待核对 / 原文不清”等标记。

讲义没写的内容，不得用模型知识伪装成讲义内容。

不同老师或不同讲义来源分别陈述，不要无来源融合。

### Markdown 最终输出要求

每个最终保留的 MD 结果至少包含：

1. Markdown 文件名 / wikilink；
2. 精确小标题、block ID 或最近可识别锚点；
3. 1～3 句话说明“这里主要讲什么”；
4. 如果来自转录讲义且存在 source / source_pdf / source_pages / source_section，可简洁附带来源信息；
5. 如果没有找到相关 Markdown，明确写：`MD：未命中相关内容`。

示例：

~~~text
MD
[[【无穷级数】向量代数：向量积(外积、叉积)及其应用#四、叉乘的重要推论与应用]]

这里主要讲：
叉积模长的几何意义、平行四边形面积，以及三角形面积等直接应用。
~~~

---

# 六、视频通道

固定视频根目录：

E:\Flix Windows\资料库\视频

默认用途只是帮助用户找到“应该去看哪个视频”，因此：

1. **只按文件名检索与匹配**；
2. 查询词可来自用户原问题、正式知识点名、Canvas / MD 标题、课程章节名、老师名；
3. 优先匹配“知识点 + 章节/专题”共同出现的文件名，而不是只命中一个宽泛词；
4. 不默认读取视频内容，不默认转录，不默认分析音轨；
5. 如果多个视频都可能相关，按相关性列出最多 1 个“优先看” + 2 个“可能相关”；
6. 如果没有明显匹配，明确写：`视频：未找到文件名明显对应的视频`；
7. 只有用户明确要求“视频里具体哪里讲”“帮我找时间点/原话”时，才升级到视频内容分析流程。

视频输出只需要文件名；必要时可附相对路径帮助区分同名文件。

示例：

~~~text
视频
优先看：
【考研数学】高数 第XX讲 空间解析几何·向量.mp4

可能相关：
- xxx.mp4
- xxx.mp4
~~~

---

# 七、关联题目 / 母题通道（可选）

关联题目不是默认硬塞结果，而是高置信度附加导航。

优先级：

1. 用户给出的公式、表达或题面在题目正文中直接出现；
2. Canvas / Markdown 明确双链到某一道题；
3. 题目的考察方向、公式与当前问题高度一致。

低相关标题词命中不够。

默认最多输出 1～3 道最直接的题，并说明它与当前知识点的关系。若没有高相关题目，可以省略整个栏目；不要为了模板输出“未命中题目”。

---

# 八、来源职责与边界

## Canvas

回答“我在哪张知识图上已经整理过这件事，以及它具体在图上的哪个框 / 节点”。

重点输出位置，不默认展开成长篇讲解。

## Markdown

回答“真正值得打开看的文字原文在哪里”。

Canvas 直接引用 MD 与转录讲义 MD 都可以成为结果，但必须精确到 Heading / block，并回读真实原文后再概述。

## 视频

回答“应该去看哪个本地视频”。

默认只做文件名导航。

## 关联题目

回答“有没有一道直接把这个知识用起来的题”。

只在高度相关时出现。

---

# 九、默认执行逻辑

普通知识点 / 公式 / 题型查询默认执行：

1. Canvas：先 Base，再排名，再回读真实 Canvas，定位 Group 层级与具体节点；
2. Markdown：先看 Canvas 直接引用 MD，再按学科轻量搜索转录讲义；
3. 视频：在固定视频目录按文件名匹配；
4. 关联题目：高相关时补充；
5. 最终只保留真正值得用户打开看的少量结果。

如果用户明确只查某一种来源，例如“只找视频”或“只看讲义”，可以只运行对应通道。

如果用户明确说：

- “我这里是不是漏了什么”；
- “讲义有没有讲”；
- “老师怎么说的”；
- “这个条件完整吗”；
- “Canvas 和讲义是不是不一样”；

则提高 Markdown / 讲义通道优先级，并允许做来源间对照。

---

# 十、来源不一致时

禁止悄悄统一或自动纠正。

需要比较时，应明确区分：

- Canvas 当前整理：……
- Markdown / 讲义原文：……
- 差异：……

如果只能确认“表述不同”，就只说明表述差异；不能从原文直接证明数学含义一致时，不自行宣布一致。

默认导航任务不主动展开这一层分析；用户看完材料回来讨论时再深入。

---

# 十一、默认输出协议

默认输出以“**在哪里 → 哪个位置 → 这里讲什么**”为核心，不展示 BM25、RRF、内部 score、Top N 等检索调试信息。

完整导航结果推荐格式：

~~~markdown
## Canvas
[[xxx.canvas]]

所在框：
→ 外层框：……
→ 内层框：……

具体位置：
→ 节点 / 引用标题 / block

这里主要整理：
1～3 句话。

## MD
[[xxx.md#某个小标题]]

这里主要讲：
1～3 句话。

## 视频
优先看：
xxx.mp4

可能相关：
- xxx.mp4

## 关联题目
[[xxx]]
这里直接使用了当前公式 / 方法。
~~~

### 命中状态必须透明

三个主来源 **Canvas / MD / 视频** 每次都必须有结果状态：

- 命中 → 给出导航位置；
- 未命中 → 明确写“未命中 / 未找到明显对应内容”。

不能因为没有结果就直接省略，否则用户无法区分“没有搜”和“搜了但没找到”。

### Canvas 特别规则

Canvas 结果不能只写：

~~~text
[[xxx.canvas]]
→ 叉乘公式
~~~

如果命中节点被 Group 包裹，必须写出完整框层级：

~~~text
所在框：
→ 外层框：……
→ 内层框：……
~~~

如果没有被任何 Group 正式包裹：

~~~text
所在框：
→ 无，节点位于 Canvas 顶层
~~~

然后再写具体节点 / 引用位置。

### 输出长度

导航优先，解释克制：

- 每个来源通常 1～3 句话概述；
- 不默认抄录大段原文；
- 不默认替用户完成整套知识讲解；
- 用户看完回来继续问，再做深入比较、推导或讨论。

---

# 十二、强制规则

1. Canvas 分支必须先 Base 后 Canvas。
2. 最终 Canvas 必须回读真实文件，并按完整矩形包含关系确认 Group 层级；`partial_overlap` 不能当作正式所属框。
3. Canvas 命中节点有多层 Group 时，按外层 → 内层全部输出；无 Group 时明确写顶层。
4. Markdown 搜索结果只是候选，最终必须回读真实 Markdown。
5. Markdown 结果必须尽量精确到 Heading / block，不能只扔一个文件名。
6. Canvas 是用户整理层，Markdown / 转录讲义是文字原文层，模型推理不能伪装成任一来源。
7. 不同老师 / 不同讲义必须保留来源边界。
8. 能判断学科时只搜索对应学科讲义库。
9. 搜索数据库只是缓存，不是事实来源。
10. 视频默认只按 `E:\Flix Windows\资料库\视频` 文件名检索；用户未要求时不要自动转录视频。
11. 遇到 [[...]]、![[...]]、block ID、Canvas node ID 时优先执行 obsidian-markdown / canvas-reader 的定位规则。
12. 默认只读；只有用户明确要求修改、补充或整理到文件时才编辑。
13. 本地资料没有命中时要明确说没有命中，不能凭模型记忆假装资料中存在。
14. 如果讲义 Markdown 标有“待核对 / 原文不清”，回答时必须同步保留该不确定性。
15. 默认不输出检索算法内部指标，除非用户是在调试 Skill 本身。

---

# 十三、最小执行策略

- 明确 wikilink / 文件 / block ID → 先精确定位。
- 普通知识点 → Canvas + Markdown + 视频文件名，题目高相关时附加。
- 用户只问做题判断 → Canvas 优先，但仍报告 MD / 视频是否命中。
- 用户明确问讲义原文 → Markdown / 讲义优先，Canvas 作为已有整理导航。
- 用户明确找视频 → 只在视频根目录按文件名匹配。
- 用户怀疑知识不完整 → Canvas + Markdown 深读，必要时做来源差异。
- 用户要求综合 → 多通道分别召回，由当前 LLM 只做相关性筛选与导航组织，不默认融合成长篇讲解。
