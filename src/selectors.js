'use strict';

/**
 * Google Chat の DOM はクラス名が難読化されており頻繁に変わるため、
 * 操作対象はすべて「アクセシビリティ上の役割 + 表示名」で指定する。
 * UI 変更で壊れた場合はこのファイルだけを直せばよい。
 *
 * 各項目は候補の配列で、上から順に試して最初に見つかったものを使う。
 * 日本語 UI を優先し、英語 UI をフォールバックとして併記している。
 *
 * `npm run inspect` を使うと、実際の画面に存在する役割と名前を一覧できる。
 */

const SELECTORS = {
  // 左ペインのスペース一覧の項目（スペース名で特定する）
  spaceLink: (name) => [
    { role: 'link', name },
    { role: 'listitem', name },
    { role: 'treeitem', name },
    { role: 'button', name },
  ],

  // スペースを開いた後の上部タブ
  tasksTab: [
    { role: 'tab', name: /^タスク$/ },
    { role: 'tab', name: /^Tasks$/i },
    { role: 'link', name: /^タスク$/ },
    { role: 'link', name: /^Tasks$/i },
  ],

  // タスクタブ内の「タスクを追加」導線
  addTaskButton: [
    { role: 'button', name: /タスクを追加/ },
    { role: 'button', name: /スペースのタスクを追加/ },
    { role: 'button', name: /^追加$/ },
    { role: 'button', name: /Add task/i },
  ],

  // 新規タスクのタイトル入力欄
  titleInput: [
    { role: 'textbox', name: /タイトル/ },
    { role: 'textbox', name: /タスク名/ },
    { role: 'textbox', name: /Title/i },
    { role: 'combobox', name: /タイトル/ },
  ],

  // 詳細（説明）の入力欄。まず「詳細を追加」を押してから現れる場合がある。
  detailsToggle: [
    { role: 'button', name: /詳細を追加/ },
    { role: 'button', name: /説明を追加/ },
    { role: 'button', name: /Add details/i },
    { role: 'button', name: /Add description/i },
  ],
  detailsInput: [
    { role: 'textbox', name: /詳細/ },
    { role: 'textbox', name: /説明/ },
    { role: 'textbox', name: /Details/i },
    { role: 'textbox', name: /Description/i },
  ],

  // 期限。日付ピッカーはクリック操作が不安定なので入力欄への直接入力を優先する。
  dueDateToggle: [
    { role: 'button', name: /日付\/時間を追加/ },
    { role: 'button', name: /日付を追加/ },
    { role: 'button', name: /期限/ },
    { role: 'button', name: /Add date/i },
  ],
  dueDateInput: [
    { role: 'textbox', name: /日付/ },
    { role: 'combobox', name: /日付/ },
    { role: 'textbox', name: /Date/i },
  ],

  // 担当者の割り当て
  assigneeToggle: [
    { role: 'button', name: /割り当て/ },
    { role: 'button', name: /担当者/ },
    { role: 'button', name: /Assign/i },
  ],
  assigneeSearchInput: [
    { role: 'textbox', name: /検索/ },
    { role: 'combobox', name: /検索/ },
    { role: 'textbox', name: /ユーザー/ },
    { role: 'textbox', name: /Search/i },
  ],

  // 作成の確定
  saveButton: [
    { role: 'button', name: /^追加$/ },
    { role: 'button', name: /^保存$/ },
    { role: 'button', name: /^完了$/ },
    { role: 'button', name: /^Add$/i },
    { role: 'button', name: /^Save$/i },
  ],

  // 既存タスク（重複判定と完了操作に使う）
  taskListItem: [
    { role: 'listitem' },
    { role: 'checkbox' },
  ],
};

module.exports = { SELECTORS };
