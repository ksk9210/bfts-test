#!/usr/bin/env node
'use strict';

/**
 * CSV の準備リストを Google Chat スペースの「共有タスク」として一括登録する。
 *
 *   node src/hawaii-chat-tasks.js --dry-run        登録計画だけを表示（ブラウザを起動しない）
 *   node src/hawaii-chat-tasks.js --inspect        スペースを開いてメンバーと UI 要素を調査
 *   node src/hawaii-chat-tasks.js --run --limit 3  先頭 3 件だけで試す
 *   node src/hawaii-chat-tasks.js --run            全件登録
 *
 * 設計方針:
 *  - CSV 1 行 = 共有タスク 1 件。まとめも分割もしない。
 *  - title は CSV の値をそのまま使う（「を入れる」等の付け足しをしない）。
 *  - 既存タスクと重複するものはスキップする。
 *  - 途中で落ちても再実行で続きから再開できるよう、成功分を .state に記録する。
 *  - 共有タスクとして作成できない場合はその場で停止する。個人 Google Tasks へ代替登録しない。
 */

const fs = require('fs');
const path = require('path');
const os = require('os');
const { parseCsvObjects } = require('./csv');
const { SELECTORS } = require('./selectors');

const ROOT = path.resolve(__dirname, '..');
const STATE_DIR = path.join(ROOT, '.state');
const DEBUG_DIR = path.join(ROOT, '.debug');
const STATE_FILE = path.join(STATE_DIR, 'created.json');

// ---------------------------------------------------------------- 引数と設定

function parseArgs(argv) {
  const args = { mode: null, limit: Infinity, headless: false };
  for (let i = 2; i < argv.length; i += 1) {
    const a = argv[i];
    if (a === '--dry-run') args.mode = 'dry-run';
    else if (a === '--inspect') args.mode = 'inspect';
    else if (a === '--run') args.mode = 'run';
    else if (a === '--limit') args.limit = Number(argv[++i]);
    else if (a === '--headless') args.headless = true;
    else if (a === '--help' || a === '-h') args.mode = 'help';
    else throw new Error(`不明な引数: ${a}`);
  }
  if (!args.mode) args.mode = 'help';
  if (!Number.isFinite(args.limit) && args.limit !== Infinity) {
    throw new Error('--limit には数値を指定してください');
  }
  return args;
}

function defaultChromeUserDataDir() {
  const home = os.homedir();
  if (process.platform === 'darwin') {
    return path.join(home, 'Library', 'Application Support', 'Google', 'Chrome');
  }
  if (process.platform === 'win32') {
    return path.join(home, 'AppData', 'Local', 'Google', 'Chrome', 'User Data');
  }
  return path.join(home, '.config', 'google-chrome');
}

function loadConfig() {
  const configPath = path.join(ROOT, 'config.json');
  if (!fs.existsSync(configPath)) {
    throw new Error(
      'config.json がありません。config.example.json をコピーして作成してください:\n' +
        '  cp config.example.json config.json'
    );
  }
  const cfg = JSON.parse(fs.readFileSync(configPath, 'utf8'));
  if (!cfg.spaceName) throw new Error('config.json の spaceName が未設定です');
  if (!cfg.chromeUserDataDir) cfg.chromeUserDataDir = defaultChromeUserDataDir();
  cfg.chromeProfileDirectory = cfg.chromeProfileDirectory || 'Default';
  cfg.chromeChannel = cfg.chromeChannel || 'chrome';
  cfg.csvPath = cfg.csvPath || 'data/hawaii_google_chat_tasks_final.csv';
  cfg.assigneeMap = cfg.assigneeMap || {};
  cfg.delayMsBetweenTasks = cfg.delayMsBetweenTasks ?? 1200;
  cfg.setDueDates = cfg.setDueDates !== false;
  return cfg;
}

// ------------------------------------------------------------ CSV → 登録計画

/** 重複判定用にタイトルを正規化する（全角空白・空白差・大小文字を吸収）。 */
function normalizeTitle(s) {
  return String(s)
    .normalize('NFKC')
    .replace(/\s+/g, '')
    .toLowerCase();
}

/** `2026-08-13` を Chat の日付欄が受け付ける `2026/08/13` に変換する。 */
function formatDueDate(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(iso).trim());
  if (!m) return null;
  return `${m[1]}/${m[2]}/${m[3]}`;
}

function buildPlan(cfg) {
  const csvPath = path.resolve(ROOT, cfg.csvPath);
  if (!fs.existsSync(csvPath)) throw new Error(`CSV が見つかりません: ${csvPath}`);
  const rows = parseCsvObjects(fs.readFileSync(csvPath, 'utf8'));

  const plan = [];
  const problems = [];

  for (const row of rows) {
    const title = (row.title || '').trim();
    if (!title) {
      problems.push({ line: row.__line, reason: 'title が空のため登録対象外' });
      continue;
    }

    const due = (row.due_date || '').trim();
    const dueFormatted = due ? formatDueDate(due) : null;
    if (due && !dueFormatted) {
      problems.push({ line: row.__line, reason: `due_date の書式が不正: ${due}` });
    }

    const hint = (row.assignee_hint || '').trim();
    // 「どちらでも」および設定に対応表が無い場合は未割り当て。勝手に推測しない。
    const mapped = cfg.assigneeMap[hint];
    const assignee = hint === '父' || hint === '母' ? (mapped || null) : null;

    plan.push({
      line: row.__line,
      category: (row.category || '').trim(),
      title, // CSV の値をそのまま使う
      details: (row.details || '').trim(),
      dueDate: cfg.setDueDates ? dueFormatted : null,
      assigneeHint: hint,
      assignee,
      shouldComplete: (row.status_hint || '').trim() === '完了',
      key: normalizeTitle(title),
    });
  }

  // CSV 内での同一タイトル重複を検出（登録は 1 回に絞る）
  const seen = new Map();
  const deduped = [];
  for (const item of plan) {
    if (seen.has(item.key)) {
      problems.push({
        line: item.line,
        reason: `CSV 内でタイトルが重複（${seen.get(item.key)} 行目と同一）: ${item.title}`,
      });
      continue;
    }
    seen.set(item.key, item.line);
    deduped.push(item);
  }

  return { plan: deduped, problems, totalRows: rows.length };
}

// ------------------------------------------------------------------ 状態管理

function loadState() {
  if (!fs.existsSync(STATE_FILE)) return { created: {} };
  try {
    return JSON.parse(fs.readFileSync(STATE_FILE, 'utf8'));
  } catch {
    return { created: {} };
  }
}

function saveState(state) {
  fs.mkdirSync(STATE_DIR, { recursive: true });
  fs.writeFileSync(STATE_FILE, JSON.stringify(state, null, 2));
}

// ------------------------------------------------------------ Playwright 補助

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** 候補リストを順に試し、最初に見つかった可視要素を返す。無ければ null。 */
async function findFirst(scope, candidates, { timeout = 4000 } = {}) {
  for (const c of candidates) {
    const locator = c.name
      ? scope.getByRole(c.role, { name: c.name })
      : scope.getByRole(c.role);
    const first = locator.first();
    try {
      await first.waitFor({ state: 'visible', timeout });
      return first;
    } catch {
      /* 次の候補へ */
    }
  }
  return null;
}

/** 見つからなければデバッグ情報を残して停止する。 */
async function requireFirst(page, scope, candidates, label) {
  const el = await findFirst(scope, candidates);
  if (!el) {
    await dumpDebug(page, `missing-${label}`);
    throw new Error(
      `UI 要素「${label}」が見つかりませんでした。Google Chat の画面構成が変わった可能性があります。\n` +
        `  .debug/ にスクリーンショットとアクセシビリティ情報を保存しました。\n` +
        `  src/selectors.js の ${label} を実際の表示名に合わせて修正してください。`
    );
  }
  return el;
}

async function dumpDebug(page, label) {
  try {
    fs.mkdirSync(DEBUG_DIR, { recursive: true });
    const stamp = label.replace(/[^\w-]/g, '_');
    await page.screenshot({ path: path.join(DEBUG_DIR, `${stamp}.png`), fullPage: true });
    const tree = await page.accessibility.snapshot({ interestingOnly: true });
    fs.writeFileSync(
      path.join(DEBUG_DIR, `${stamp}.a11y.json`),
      JSON.stringify(tree, null, 2)
    );
  } catch {
    /* デバッグ出力の失敗で本処理を止めない */
  }
}

/** アクセシビリティツリーを平坦化して {role, name} の一覧にする。 */
function flattenA11y(node, out = []) {
  if (!node) return out;
  if (node.role && node.name) out.push({ role: node.role, name: node.name });
  for (const child of node.children || []) flattenA11y(child, out);
  return out;
}

// ------------------------------------------------------------- ブラウザ起動

async function launch(cfg, args) {
  const { chromium } = require('playwright');

  if (!fs.existsSync(cfg.chromeUserDataDir)) {
    throw new Error(
      `Chrome のプロファイルが見つかりません: ${cfg.chromeUserDataDir}\n` +
        'config.json の chromeUserDataDir を実環境のパスに設定してください。'
    );
  }

  let context;
  try {
    context = await chromium.launchPersistentContext(cfg.chromeUserDataDir, {
      channel: cfg.chromeChannel,
      headless: args.headless,
      viewport: { width: 1440, height: 960 },
      args: [`--profile-directory=${cfg.chromeProfileDirectory}`],
    });
  } catch (e) {
    if (/ProcessSingleton|SingletonLock|already running|Failed to create/i.test(e.message)) {
      throw new Error(
        'Chrome のプロファイルをロックできませんでした。実行前に Chrome を完全に終了してください。\n' +
          `元のエラー: ${e.message.split('\n')[0]}`
      );
    }
    throw e;
  }
  return context;
}

/** スペースを開いてタスクタブを表示する。 */
async function openSpaceTasks(page, cfg) {
  console.log(`  Google Chat を開いています…`);
  await page.goto('https://chat.google.com/', { waitUntil: 'domcontentloaded', timeout: 60000 });

  // ログイン画面に飛ばされた場合はここで止める（認証情報は扱わない）
  if (/accounts\.google\.com/.test(page.url())) {
    throw new Error(
      'Google のログイン画面が表示されました。対象アカウントでログイン済みの Chrome プロファイルを\n' +
        'config.json の chromeUserDataDir / chromeProfileDirectory に指定してください。'
    );
  }

  await page.waitForLoadState('networkidle', { timeout: 60000 }).catch(() => {});
  await sleep(2000);

  console.log(`  スペース「${cfg.spaceName}」を探しています…`);
  const space = await findFirst(page, SELECTORS.spaceLink(cfg.spaceName), { timeout: 15000 });
  if (!space) {
    await dumpDebug(page, 'missing-space');
    throw new Error(
      `スペース「${cfg.spaceName}」が左ペインに見つかりませんでした。\n` +
        '  スペース名が正確か、当該アカウントがそのスペースのメンバーかを確認してください。\n' +
        '  .debug/missing-space.png に画面を保存しました。'
    );
  }
  await space.click();
  await sleep(2500);

  console.log('  タスクタブを開いています…');
  const tab = await requireFirst(page, page, SELECTORS.tasksTab, 'tasksTab');
  await tab.click();
  await sleep(2500);

  return page;
}

/** タスクタブ内の作業対象フレームを返す（iframe 化されている場合に対応）。 */
async function resolveTaskScope(page) {
  for (const frame of page.frames()) {
    try {
      const btn = await findFirst(frame, SELECTORS.addTaskButton, { timeout: 1500 });
      if (btn) return frame;
    } catch {
      /* 次のフレームへ */
    }
  }
  return page;
}

/** 現在スペースに存在する共有タスクのタイトル一覧を読み取る。 */
async function readExistingTitles(scope) {
  const texts = await scope
    .locator('[role="listitem"], [role="checkbox"], [data-id]')
    .allInnerTexts()
    .catch(() => []);

  const titles = new Set();
  for (const t of texts) {
    const firstLine = String(t).split('\n').map((s) => s.trim()).filter(Boolean)[0];
    if (firstLine) titles.add(normalizeTitle(firstLine));
  }
  return titles;
}

// ------------------------------------------------------------ タスク 1 件作成

async function createTask(page, scope, item, cfg) {
  const addBtn = await requireFirst(page, scope, SELECTORS.addTaskButton, 'addTaskButton');
  await addBtn.click();
  await sleep(600);

  // タイトル（CSV の値をそのまま入力する）
  const titleBox = await requireFirst(page, scope, SELECTORS.titleInput, 'titleInput');
  await titleBox.fill(item.title);
  await sleep(200);

  // 詳細
  if (item.details) {
    let detailsBox = await findFirst(scope, SELECTORS.detailsInput, { timeout: 1500 });
    if (!detailsBox) {
      const toggle = await findFirst(scope, SELECTORS.detailsToggle, { timeout: 1500 });
      if (toggle) {
        await toggle.click();
        await sleep(400);
        detailsBox = await findFirst(scope, SELECTORS.detailsInput, { timeout: 3000 });
      }
    }
    if (detailsBox) {
      await detailsBox.fill(item.details);
      await sleep(200);
    } else {
      console.log(`      ! 詳細欄が見つからず details を設定できませんでした`);
    }
  }

  // 期限
  if (item.dueDate) {
    let dateBox = await findFirst(scope, SELECTORS.dueDateInput, { timeout: 1500 });
    if (!dateBox) {
      const toggle = await findFirst(scope, SELECTORS.dueDateToggle, { timeout: 1500 });
      if (toggle) {
        await toggle.click();
        await sleep(500);
        dateBox = await findFirst(scope, SELECTORS.dueDateInput, { timeout: 3000 });
      }
    }
    if (dateBox) {
      await dateBox.fill(item.dueDate);
      await page.keyboard.press('Enter');
      await sleep(400);
    } else {
      console.log(`      ! 日付欄が見つからず due_date を設定できませんでした`);
    }
  }

  // 担当者（config で明示的に対応付けた場合のみ）
  let assigned = false;
  if (item.assignee) {
    const toggle = await findFirst(scope, SELECTORS.assigneeToggle, { timeout: 2000 });
    if (toggle) {
      await toggle.click();
      await sleep(500);
      const search = await findFirst(scope, SELECTORS.assigneeSearchInput, { timeout: 3000 });
      if (search) {
        await search.fill(item.assignee);
        await sleep(1200);
        const option = scope.getByRole('option', { name: new RegExp(escapeRe(item.assignee)) }).first();
        const fallback = scope.getByText(item.assignee, { exact: false }).first();
        const target = (await option.count()) > 0 ? option : fallback;
        if ((await target.count()) > 0) {
          await target.click();
          assigned = true;
          await sleep(400);
        }
      }
    }
    if (!assigned) {
      console.log(`      ! 担当者「${item.assignee}」を選択できず、未割り当てで作成します`);
    }
  }

  // 確定
  const save = await requireFirst(page, scope, SELECTORS.saveButton, 'saveButton');
  await save.click();
  await sleep(cfg.delayMsBetweenTasks);

  return { assigned };
}

/** 作成済みタスクにチェックを入れて完了状態にする。 */
async function completeTask(scope, title) {
  const row = scope
    .locator('[role="listitem"]')
    .filter({ hasText: title })
    .first();
  if ((await row.count()) === 0) return false;

  const box = row.getByRole('checkbox').first();
  if ((await box.count()) === 0) return false;

  await box.click();
  await sleep(800);
  return true;
}

function escapeRe(s) {
  return String(s).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

// ---------------------------------------------------------------- 各実行モード

function printPlan(planResult, cfg) {
  const { plan, problems, totalRows } = planResult;

  const byCategory = new Map();
  const byDue = new Map();
  let toComplete = 0;
  let toAssign = 0;
  let hintFather = 0;
  let hintMother = 0;

  for (const t of plan) {
    byCategory.set(t.category, (byCategory.get(t.category) || 0) + 1);
    byDue.set(t.dueDate || '(なし)', (byDue.get(t.dueDate || '(なし)') || 0) + 1);
    if (t.shouldComplete) toComplete += 1;
    if (t.assignee) toAssign += 1;
    if (t.assigneeHint === '父') hintFather += 1;
    if (t.assigneeHint === '母') hintMother += 1;
  }

  console.log('\n===== 登録計画 =====');
  console.log(`CSV データ行数          : ${totalRows}`);
  console.log(`登録予定タスク数        : ${plan.length}`);
  console.log(`完了状態にする予定      : ${toComplete}`);
  console.log(`担当者を設定する予定    : ${toAssign}（assignee_hint 父=${hintFather} / 母=${hintMother}）`);
  if (toAssign === 0 && hintFather + hintMother > 0) {
    console.log('  ※ config.json の assigneeMap が未設定のため、全件未割り当てで作成します。');
  }

  console.log('\n-- カテゴリ別 --');
  for (const [k, v] of [...byCategory.entries()].sort((a, b) => b[1] - a[1])) {
    console.log(`  ${String(k).padEnd(12)} ${v}`);
  }

  console.log('\n-- 期限別 --');
  for (const [k, v] of [...byDue.entries()].sort()) {
    console.log(`  ${k}  ${v}`);
  }

  if (problems.length) {
    console.log('\n-- 注意が必要な行 --');
    for (const p of problems) console.log(`  CSV ${p.line} 行目: ${p.reason}`);
  }

  console.log('\n-- 先頭 5 件のプレビュー --');
  for (const t of plan.slice(0, 5)) {
    console.log(
      `  [${t.dueDate || '期限なし'}] ${t.title}` +
        (t.details ? `\n      詳細: ${t.details}` : '') +
        (t.assignee ? `\n      担当: ${t.assignee}` : '') +
        (t.shouldComplete ? '\n      → 作成後に完了にする' : '')
    );
  }
  console.log('\n（--dry-run のためブラウザは起動していません）');
}

async function runInspect(cfg, args) {
  const context = await launch(cfg, args);
  const page = context.pages()[0] || (await context.newPage());
  try {
    await openSpaceTasks(page, cfg);
    const scope = await resolveTaskScope(page);

    fs.mkdirSync(DEBUG_DIR, { recursive: true });
    await dumpDebug(page, 'inspect-tasks-tab');

    const tree = await page.accessibility.snapshot({ interestingOnly: true });
    const flat = flattenA11y(tree);

    console.log('\n===== 操作可能な要素（role / name）=====');
    const interesting = flat.filter((n) =>
      ['button', 'tab', 'textbox', 'combobox', 'checkbox', 'listitem', 'link', 'option'].includes(n.role)
    );
    for (const n of interesting.slice(0, 200)) {
      console.log(`  ${n.role.padEnd(10)} ${n.name}`);
    }
    console.log(`\n（全 ${interesting.length} 件。完全版は .debug/inspect-tasks-tab.a11y.json）`);

    const existing = await readExistingTitles(scope);
    console.log(`\n===== 既存タスクとして認識した件数: ${existing.size} =====`);
    for (const t of [...existing].slice(0, 30)) console.log(`  ${t}`);

    console.log(
      '\nスペースメンバーの表示名は、Chat の画面右上「メンバーを表示」から確認し、\n' +
        'config.json の assigneeMap（父 / 母）に正確に転記してください。'
    );
  } finally {
    await context.close();
  }
}

async function runCreate(cfg, args, planResult) {
  const { plan, problems } = planResult;
  const state = loadState();

  const context = await launch(cfg, args);
  const page = context.pages()[0] || (await context.newPage());

  const report = {
    created: 0,
    skippedDuplicate: 0,
    completed: 0,
    assigned: 0,
    failed: [],
  };

  try {
    await openSpaceTasks(page, cfg);
    const scope = await resolveTaskScope(page);

    console.log('  既存タスクを読み取っています…');
    const existing = await readExistingTitles(scope);
    console.log(`  既存タスク: ${existing.size} 件`);

    const targets = plan.slice(0, args.limit === Infinity ? plan.length : args.limit);
    console.log(`\n===== 登録開始（対象 ${targets.length} 件）=====\n`);

    for (let i = 0; i < targets.length; i += 1) {
      const item = targets[i];
      const pos = `[${i + 1}/${targets.length}]`;

      if (state.created[item.key]) {
        console.log(`${pos} スキップ（前回実行で登録済み）: ${item.title}`);
        report.skippedDuplicate += 1;
        continue;
      }
      if (existing.has(item.key)) {
        console.log(`${pos} スキップ（既存の共有タスクと重複）: ${item.title}`);
        report.skippedDuplicate += 1;
        continue;
      }

      try {
        console.log(`${pos} 作成: ${item.title}`);
        const { assigned } = await createTask(page, scope, item, cfg);
        report.created += 1;
        if (assigned) report.assigned += 1;

        if (item.shouldComplete) {
          const ok = await completeTask(scope, item.title);
          if (ok) {
            report.completed += 1;
            console.log(`      → 完了状態にしました`);
          } else {
            console.log(`      ! 完了操作に失敗（未完了のまま）`);
          }
        }

        state.created[item.key] = {
          title: item.title,
          line: item.line,
          assigned,
          completed: item.shouldComplete,
          at: new Date().toISOString(),
        };
        saveState(state);
        existing.add(item.key);
      } catch (e) {
        const msg = e.message.split('\n')[0];
        console.log(`      × 失敗: ${msg}`);
        report.failed.push({ line: item.line, title: item.title, reason: msg });
        await dumpDebug(page, `fail-line-${item.line}`);
        saveState(state);

        // UI が壊れている場合は以降も全滅するため、連続失敗で打ち切る
        if (report.failed.length >= 3 && report.created === 0) {
          throw new Error(
            '3 件連続で失敗し、1 件も作成できていません。セレクタが実際の UI と合っていない可能性が高いため中断します。\n' +
              '`npm run inspect` で実際の role / name を確認し、src/selectors.js を修正してください。'
          );
        }
      }
    }
  } finally {
    saveState(state);
    await context.close();
  }

  // ------------------------------------------------------------ 最終報告
  console.log('\n===== 実行結果 =====');
  console.log(`新規登録数              : ${report.created}`);
  console.log(`重複のためスキップ      : ${report.skippedDuplicate}`);
  console.log(`完了状態で登録          : ${report.completed}`);
  console.log(`担当者を設定            : ${report.assigned}`);
  console.log(`登録できなかった項目    : ${report.failed.length}`);
  if (report.failed.length) {
    for (const f of report.failed) console.log(`  CSV ${f.line} 行目「${f.title}」: ${f.reason}`);
  }
  if (problems.length) {
    console.log(`\nCSV 側の注意 (${problems.length} 件):`);
    for (const p of problems) console.log(`  ${p.line} 行目: ${p.reason}`);
  }

  fs.mkdirSync(STATE_DIR, { recursive: true });
  fs.writeFileSync(path.join(STATE_DIR, 'last-report.json'), JSON.stringify(report, null, 2));
  console.log('\n詳細は .state/last-report.json に保存しました。');
}

function printHelp() {
  console.log(`
CSV の準備リストを Google Chat スペースの共有タスクとして登録します。

  npm run plan      登録計画を表示（ブラウザ起動なし・安全）
  npm run inspect   スペースを開いて UI 要素とメンバーを調査
  npm run pilot     先頭 3 件だけ実際に登録して動作確認
  npm run run       全件登録

事前準備:
  1) npm install && npx playwright install chrome
  2) cp config.example.json config.json してから編集
  3) Chrome を完全に終了してから実行

オプション:
  --limit N    先頭 N 件だけ処理する
  --headless   ヘッドレスで実行（初回は非推奨。画面を見ながらの実行を勧めます）
`);
}

// -------------------------------------------------------------------- main

(async () => {
  let args;
  try {
    args = parseArgs(process.argv);
  } catch (e) {
    console.error(`エラー: ${e.message}`);
    process.exit(2);
  }

  if (args.mode === 'help') {
    printHelp();
    return;
  }

  try {
    const cfg = loadConfig();
    const planResult = buildPlan(cfg);

    if (args.mode === 'dry-run') {
      printPlan(planResult, cfg);
      return;
    }
    if (args.mode === 'inspect') {
      await runInspect(cfg, args);
      return;
    }
    await runCreate(cfg, args, planResult);
  } catch (e) {
    console.error(`\n中断しました: ${e.message}`);
    console.error(
      '\n共有タスクとして登録できないため、個人 Google Tasks 等への代替登録は行っていません。'
    );
    process.exit(1);
  }
})();
