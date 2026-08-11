'use strict';

/**
 * 依存ライブラリなしの RFC 4180 準拠 CSV パーサ。
 * BOM、CRLF、引用符付きフィールド、フィールド内の改行・カンマ・二重引用符に対応する。
 */
function parseCsv(text) {
  // UTF-8 BOM を除去（今回の CSV は BOM 付き）
  if (text.charCodeAt(0) === 0xfeff) text = text.slice(1);

  const rows = [];
  let row = [];
  let field = '';
  let inQuotes = false;
  let i = 0;

  while (i < text.length) {
    const ch = text[i];

    if (inQuotes) {
      if (ch === '"') {
        if (text[i + 1] === '"') {
          field += '"'; // エスケープされた二重引用符
          i += 2;
          continue;
        }
        inQuotes = false;
        i += 1;
        continue;
      }
      field += ch;
      i += 1;
      continue;
    }

    if (ch === '"') {
      inQuotes = true;
      i += 1;
      continue;
    }
    if (ch === ',') {
      row.push(field);
      field = '';
      i += 1;
      continue;
    }
    if (ch === '\r') {
      i += 1; // CRLF の CR は読み飛ばす
      continue;
    }
    if (ch === '\n') {
      row.push(field);
      rows.push(row);
      row = [];
      field = '';
      i += 1;
      continue;
    }
    field += ch;
    i += 1;
  }

  // 末尾に改行が無い場合の最終行を回収する
  if (field !== '' || row.length > 0) {
    row.push(field);
    rows.push(row);
  }

  // 完全な空行を捨てる（末尾の空行対策）
  return rows.filter((r) => r.some((c) => c.trim() !== ''));
}

/** ヘッダ行を持つ CSV をオブジェクト配列に変換する。 */
function parseCsvObjects(text) {
  const rows = parseCsv(text);
  if (rows.length === 0) return [];
  const header = rows[0].map((h) => h.trim());
  return rows.slice(1).map((cells, idx) => {
    const obj = {};
    header.forEach((key, col) => {
      obj[key] = (cells[col] ?? '').trim();
    });
    // CSV 上の行番号（ヘッダ = 1 行目）。エラー報告で原本を追えるようにする。
    obj.__line = idx + 2;
    return obj;
  });
}

module.exports = { parseCsv, parseCsvObjects };
