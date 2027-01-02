/*
 * Multi-JAgent 前端入口（Vite / ES module）。
 *
 * 原有前端是「经典脚本 + 显式加载顺序」的架构：5 个文件都是 IIFE，
 * 彼此只通过 window.MJ 共享状态。这里按原 index.html 中的加载顺序做
 * 副作用导入，保证挂载顺序与改造前完全一致（ES module 的 import 语句
 * 按书写顺序同步求值，等价于原来的 5 个 <script defer>）：
 *
 *   constants -> ui_sync -> inspector -> views_workspace -> users -> app
 *
 * （ui_sync.js 是 Sprint 3 / BUG-UI-SYNC-01 新增的纯函数层：状态同步判定与 run 视图
 *  模型，只依赖 constants.js，必须在 app.js 之前求值。）
 *
 * 说明：这些文件内部没有顶层变量/函数声明（全部包在 IIFE 里），
 * 因此从经典脚本切换为 ES module 不会改变它们的可见性与行为；
 * 模块默认是严格模式，与各文件内部的 'use strict' 一致。
 */
import './js/constants.js';
import './js/ui_sync.js';
import './js/inspector_metrics.js';
import './js/inspector_chart.js';
import './js/inspector.js';
import './js/views_billing_evals.js';
import './js/views_project_ext.js';
import './js/views_workspace.js';
import './js/users_api.js';
import './js/users_render.js';
import './js/users.js';
import './js/app_core.js';
import './js/app_render_shell.js';
import './js/app_render_overlays.js';
import './js/app_stream.js';
import './js/app_sync.js';
import './js/app_actions.js';
import './js/app_forms.js';
import './app.js';
