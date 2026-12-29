# DeskFlow UI 设计规范

版本 1.0.0　|　配套：`design-system.json`（令牌与界面清单）、`wireframe.html`（低保真线框）
契约源：`requirements.json`、`product/contracts.md`（§3 前端契约、§2 接口契约）。**不新增状态、优先级、分类枚举。**

## 1. 设计概念与品牌气质

**概念：「盖章流转的工单票据」**。员工提交一张工单，像把一张纸单递进窗口：它需要有编号、有状态、有截止时间、有批注。所以界面用**暖纸色画布（#F4F2ED）+ 深墨蓝主色（#17324D）+ 陶土橙唯一强调色（#C0562E）**，用 1px 细边框和留白划分层次，用等宽字体呈现工单号与 SLA 倒计时，让数据本身成为视觉主角。

气质：务实、克制、有秩序、可读优先。明确避免紫色渐变、玻璃拟态、大阴影堆叠、纯图标表达状态、低于 4.5:1 的浅灰正文。

四条落地原则：

1. **一屏回答一个问题**：我的工单到哪步 / 现在该处理谁 / 队列是否健康。
2. **颜色 + 文字 + 符号三重编码**：状态、优先级、SLA 一律带中文标签（NFR-005）。
3. **不给不可点的入口**：无权限的按钮不渲染，而不是点了才 403。
4. **写操作原地反馈**：成功只更新该行/该卡片并 toast，失败保留用户输入。

## 2. 设计令牌

- **颜色**：`brand #17324D`（顶栏、主按钮、标题）、`brandStrong #0E2135`（hover）、`brandSoft #E6EDF4`（选中底）、`canvas #F4F2ED`、`surface #FFFFFF`、`ink #141B22`、`muted #5B6773`、`accent #C0562E`（焦点轮廓、链接、当前导航下划线）、`success #1F7A5C`、`warning #8A5A06`、`danger #B42318`、`border #D8D4CC`。枚举色见 `design-system.json.colors.status|priority|sla`，每项含 `fg/bg/border/label/symbol`。
- **字体**：`system-ui, -apple-system, 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', sans-serif`；等宽 `ui-monospace, Consolas, monospace`。字号档：12 / 13 / 15 / 18 / 22 / 28，正文 15px，行高 1.6，不使用 300 及以下字重。
- **间距**：4 基数，8/12/16/24/32/48；页面栅格最大 1120px，卡片内边距 20px（移动 16px），区块间距 24px，点击目标 ≥ 44px。
- **圆角**：4 / 8 / 12 / 999。**阴影**：`sm` 仅用于浮层与 toast，列表行默认只用边框。**动效**：120/200/320ms，`cubic-bezier(0.2,0,0,1)`；只动 `opacity` 与 `transform`；`prefers-reduced-motion` 下全部时长置 0.01ms。

## 3. 布局与响应式

顶部 `#nav`（品牌 + 角色化导航 + 用户名 + 退出）→ 页面头（h1 + `#list-count` + 主操作）→ 筛选栏 `#filters` → 主内容（`data-state`）→ `#pagination`；全局 `#error-banner`（顶部）与 `#toast`（底部居中）。

| 断点 | 宽度 | 导航 | 筛选栏 | 列表 |
| --- | --- | --- | --- | --- |
| 桌面 | ≥1024px | 单行，右侧用户区 | 单行 | 7 列表格 |
| 平板 | 641–1023px | 单行 | 两列折行 | 隐藏更新时间/分类列 |
| 窄屏 | 375–640px | 折两行、可横向滑动自身，不产生页面横向滚动 | 单列堆叠 | `thead` 隐藏，`.ticket-row` 折为卡片 |

375px 下 `body` 必须无横向滚动（NFR-006）：所有容器 `min-width: 0`、长文本 `overflow-wrap: anywhere`，工单号与时间不换行但可折行。

## 4. 页面规范（6 视图，hash 路由）

**4.1 登录 `#/login`**：品牌区（DF 标记 + 标语 + 「仅供内部演示」徽标）／`#login-form`（用户名、口令、`#login-submit`）／`#login-error`（aria-live=assertive）／`#demo-accounts`（按角色分组的演示账号，含填入按钮）。401 统一显示「用户名或口令不正确，请重新输入」，不指出哪个字段错；成功后按角色跳 `#/my-tickets`、`#/workbench`、`#/overview`。

**4.2 我的工单 `#/my-tickets`**（全部角色，固定 `scope=mine`）：头「我的工单」+`#list-count`（`共 N 张`，取接口 `total`）+「新建工单」；筛选栏 = 搜索 `#filter-q`、状态 `#filter-status`、分类 `#filter-category`、排序 `#sort-select`、清空筛选；`#filter-assignee` 与 `#filter-sla` 节点保留但对员工 `hidden`。默认 `status=open`、`sort=updated_desc`。空态：「你还没有提交过工单，点击新建工单开始报修」；筛选后空态：「当前筛选条件下没有匹配的工单，可调整筛选或清空搜索词」。

**4.3 新建工单 `#/tickets/new`**：4 字段——标题（1–120）、描述（10–4000，含「还需 X 个字符」计数）、分类（6 项）、优先级（4 项）。选完优先级即时显示「首次响应目标 Xh / 解决目标 Yh」。错误区 `#ticket-form-error` + 各字段内联提示，首个错误字段自动聚焦；成功 toast「工单已提交，工单号 DF-000012」并跳详情。

**4.4 工单详情 `#/tickets/{code}`**：头部（等宽 `#detail-code`、标题、`#detail-status`、`#detail-priority`、SLA 胶囊 `#detail-sla`）；信息栅格（提交人、受理人 `#detail-assignee`、分类、创建/更新时间、解决说明）；操作条按角色与状态渲染——`#action-claim`（new 且 agent/manager）、`#action-priority`／`#action-assign`（非 closed 且 agent/manager）、`#action-resolve`（in_progress 且 agent/manager）、`#action-close`／`#action-reopen`（resolved 且仅提交人）；`closed` 时隐藏全部写入口并显示「工单已关闭，仅可查看，不能继续评论或修改」。下方 `#event-list` 时间线（含中文动作描述，内部事件带「内部」徽标，仅 agent/manager 渲染）与评论区 `#comment-list` + `#comment-form`（`#comment-internal` 仅 agent/manager，带「内部备注（仅 IT 可见）」文字与左侧粗边框）。403 → `#forbidden`「无权访问该工单」且不渲染任何内容；404 → 「工单不存在或已被移除」。

**4.5 支持工作台 `#/workbench`**（agent/manager）：头「支持工作台」+ 计数 + 快捷筛选（全部未关闭 / SLA 超期 / SLA 临近 / 未分配）；筛选栏含全部 6 项与排序（默认 `sort=priority_created`）；表格列 = 工单号 / 标题 / 优先级 / 状态 / SLA / 受理人 / 操作，行内 `data-action=claim|priority|assign|open-ticket`。支持 hash 查询串（如 `#/workbench?status=open&priority=high&sla=near`）与控件双向同步。409 冲突 → `#error-banner` 显示「该工单已被 li.wei 受理，请刷新查看最新状态」并刷新该行。员工访问时只渲染 `#forbidden`「支持工作台仅 IT 支持团队可见」，不循环重定向。

**4.6 概览 `#/overview`**（manager）：头「队列概览」+ 本地化生成时间 + 窗口选择（7/14/30 天）；`#overview-cards` 每卡为 `<a>`，带 `data-metric`（`open_total`、`closed_total`、`by_status.new|in_progress|resolved`、`by_priority.*`、`by_category.*`、`sla_breached`、`sla_near`、`avg_resolve_hours`）与 `data-drill="<hash 链接>"`，跳到 `#/workbench?…` 且列表 `total` 与指标相等（AC-016）；`#overview-daily` 为双色柱（新建/解决）+ 中文图例 + 等价每日明细列表；脚注说明口径（未关闭 = 状态不为已关闭；SLA 风险仅统计新建与处理中；平均解决耗时样本数）。数值一律取接口，前端不重算 SLA。

## 5. 浮层规范

只有三种输入型浮层：**解决说明**（≥5 字符）、**重开原因**（≥5 字符，标题「仍有问题？说明原因」）、**指派受理人**（列表来自 `/api/users`，含「取消指派」）。统一 `role="dialog" aria-modal="true"`、`aria-labelledby` 指向标题，打开时聚焦首字段，Tab 循环，Esc 关闭，关闭后焦点回到触发按钮。不使用浮层承载详情页（详情是整页路由）。

## 6. 表单校验与文案语气

前端先做与 `contracts.md §2.3` 一致的长度校验并就地提示，最终以服务端 400 的 `error.fields` 为准：逐字段内联 + 首个错误聚焦，**不创建工单、不清空输入**。提示语格式 = 发生了什么 + 下一步怎么做，例如「问题描述至少 10 个字符，请补充故障现象」「解决说明至少 5 个字符，请写明处理结果」。不用「Error」「非法请求」等术语；按钮用动词：登录、提交工单、应用筛选、清空筛选、受理、改优先级、指派、解决、确认已解决、仍有问题、发表评论、重试、返回我的工单。

## 7. 状态与反馈

- 数据区统一 `data-state="loading|ready|empty|error"`；加载显示「加载中…」+ 骨架条，空态与错误态必须中文且带下一步按钮（清空筛选 / 重试）。
- 写操作成功：原地更新行或详情头部 → `#toast`（`role="status" aria-live="polite"`，3.5s）→ 再刷新列表计数；失败：`#error-banner`（`role="alert"`）显示接口 `message`。
- SLA 胶囊：`剩余 3 小时 20 分` / `已超期 2 小时` / `不适用`，颜色 + 符号 + 文字三重编码。
- 时间：接口为 UTC ISO，前端本地化为 `YYYY-MM-DD HH:mm`，`title` 中保留 UTC 原值。

## 8. 可访问性清单

1. 对比度：正文 15.6:1，辅助文字 5.9:1，主按钮 12.6:1，所有徽标 ≥4.5:1；`accent` 不用于正文。
2. 键盘：登录、提单、评论、受理、解决、关闭、重开均可 Tab + Enter 完成；浮层内焦点循环与 Esc 关闭；不使用正 `tabindex`。
3. 焦点：`:focus-visible` 2px accent 轮廓 + 2px 偏移，绝不用 `outline:none` 而不给替代。
4. 语义：每页一个 h1；区块 h2 不跳级；表格用 `thead/th scope=col`，卡片化用 `dl`；装饰图标 `aria-hidden`。
5. 状态不只靠颜色：徽标必含中文文字与符号（NFR-005）。
6. 表单：可见 `label for`，错误经 `aria-describedby` 关联并进入 aria-live 区。
7. 动效：`prefers-reduced-motion` 下关闭动画，骨架改静态文字。
8. 窄屏：375px 无横向滚动，点击目标 ≥44px。

## 9. 前端交接清单

1. 文件：`app/static/index.html`（含 `<div id="app">` 与 `/static/styles.css`、`/static/app.js` 引用）、`styles.css`（令牌落为 `:root` CSS 变量，命名与 `design-system.json` 键一致）、`app.js`（hash 路由 + 渲染 + `escapeHtml`）。
2. 必须保留 `contracts.md §3.2` 全部 DOM id 与 `data-action` 锚点；概览卡片保留 `data-metric` + `data-drill`。
3. 所有 API 与用户文本插入前经 `escapeHtml()`（至少转义 `& < > " '`）或改用 `textContent`；禁止未转义字符串拼 `innerHTML`。
4. 列表计数与分页一律使用接口 `total`，不得用 `items.length`。
5. 401 时清空视图跳 `#/login`；不在 localStorage 存口令；无 CDN、无外链字体。
6. 徽标渲染：`<span class="badge" data-status="new">新建</span>`、`<span class="badge" data-priority="high">高</span>`，文字必填。
