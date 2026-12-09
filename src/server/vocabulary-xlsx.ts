import ExcelJS from "exceljs";
import type { Cell, CellRichTextValue } from "exceljs";
import { fromBuffer } from "yauzl";

export const genericVocabularyReadError =
  "Не удалось прочитать XLSX. Проверьте формат, ограничения файла и отсутствие макросов или внешних подключений.";

export class VocabularyValidationError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "VocabularyValidationError";
  }
}

export function vocabularyErrorMessage(error: unknown): string {
  return error instanceof VocabularyValidationError ? error.message : genericVocabularyReadError;
}

export const vocabularyHeaders = [
  "Level", "Unit", "Day", "Word", "Translation", "Part of Speech", "Definition",
  "Example 1", "Example 2", "Alternative Answers", "Image", "Audio", "Word ID", "Sense ID", "CEFR",
] as const;

type Header = typeof vocabularyHeaders[number];
export type VocabularyRow = {
  line: number; level: string; unit: string; day: number; word: string; translation: string;
  part_of_speech: string; definition: string; example_1: string; example_2: string;
  alternative_answers: string[]; image: string; audio: string; word_key: string; sense_key: string;
  cefr?: string;
};

const maxFile = 2 * 1024 * 1024;
const maxExpanded = 12 * 1024 * 1024;
const maxRows = 1000;
const required = ["Level", "Unit", "Day", "Word", "Translation", "Word ID", "Sense ID"];
const limits: Partial<Record<Header, number>> = {
  Level: 60, Unit: 120, Word: 120, Translation: 250, "Word ID": 120, "Sense ID": 120,
};

function inspectArchive(bytes: Buffer): Promise<void> {
  return new Promise((resolve, reject) => {
    fromBuffer(bytes, { lazyEntries: true }, (error, zip) => {
      if (error) return reject(error);
      let expanded = 0;
      let actual = 0;
      zip.on("error", reject);
      zip.on("end", resolve);
      zip.on("entry", (entry) => {
        expanded += entry.uncompressedSize;
        const active = /(^|\/)(vba[^/]*|externalLinks|embeddings|activeX|macrosheets|connections\.xml)(\/|$)/i;
        if (expanded > maxExpanded || zip.entryCount > 100 || active.test(entry.fileName)
          || (entry.generalPurposeBitFlag & 1)) {
          zip.close();
          reject(new VocabularyValidationError("Архив превышает лимит или содержит защищённые, внешние либо активные компоненты."));
          return;
        }
        if (entry.fileName.endsWith("/")) {
          zip.readEntry();
          return;
        }
        zip.openReadStream(entry, (streamError, stream) => {
          if (streamError) {
            zip.close();
            reject(streamError);
            return;
          }
          stream.on("error", (failure) => {
            zip.close();
            reject(failure);
          });
          stream.on("data", (chunk: Buffer) => {
            actual += chunk.length;
            if (actual > maxExpanded) {
              stream.destroy();
              zip.close();
              reject(new VocabularyValidationError("Превышен лимит распакованного файла."));
            }
          });
          stream.on("end", () => zip.readEntry());
        });
      });
      zip.readEntry();
    });
  });
}

function readCellText(cell: Cell): string {
  const raw = cell.text as unknown;
  if (typeof raw === "string") return raw;
  if (raw && typeof raw === "object" && "richText" in raw && Array.isArray((raw as CellRichTextValue).richText)) {
    return (raw as CellRichTextValue).richText.map((part) => part.text ?? "").join("");
  }
  return raw == null ? "" : String(raw);
}

function readCellValue(cell: Cell, header: Header): string {
  if ((header === "Image" || header === "Audio") && cell.type === ExcelJS.ValueType.Hyperlink) {
    const target = typeof cell.hyperlink === "string" ? cell.hyperlink.trim() : "";
    if (target) return target.normalize("NFC");
  }
  return readCellText(cell).trim().normalize("NFC");
}

export async function readVocabulary(bytes: Buffer) {
  if (!bytes.length || bytes.length > maxFile) throw new VocabularyValidationError("Допустим XLSX объёмом до 2 МБ.");
  await inspectArchive(bytes);
  const workbook = new ExcelJS.Workbook();
  await workbook.xlsx.load(Uint8Array.from(bytes).buffer);
  const sheet = workbook.worksheets[0];
  if (!sheet || workbook.worksheets.length !== 1) throw new VocabularyValidationError("Поместите словарь на один лист.");

  const columns = new Map<Header, number>();
  const errors: string[] = [];
  sheet.getRow(1).eachCell((cell, index) => {
    const header = typeof cell.value === "string" ? cell.value.trim() as Header : null;
    if (!header || !vocabularyHeaders.includes(header) || columns.has(header)) {
      errors.push(`Строка 1, столбец ${index}: неизвестный или повторяющийся заголовок.`);
    } else columns.set(header, index);
  });
  for (const header of required) {
    if (!columns.has(header as Header)) errors.push(`Строка 1: отсутствует столбец ${header}.`);
  }
  if (errors.length) return { rows: [], errors };
  if (sheet.rowCount > maxRows + 1) throw new VocabularyValidationError("Файл должен содержать не более 1 000 строк данных.");

  const rows: VocabularyRow[] = [];
  const senses = new Map<string, number>();
  const prompts = new Map<string, number>();
  const setSizes = new Map<string, number>();
  const headerPositions = new Set(columns.values());
  sheet.eachRow((row, line) => {
    if (line === 1) return;
    const rowErrors: string[] = [];
    const values = new Map<Header, string>();
    row.eachCell((cell, index) => {
      if (!headerPositions.has(index)) rowErrors.push(`Столбец ${index} без заголовка.`);
      else if (cell.type !== ExcelJS.ValueType.String && cell.type !== ExcelJS.ValueType.Number
        && cell.type !== ExcelJS.ValueType.Hyperlink && cell.type !== ExcelJS.ValueType.RichText) {
        rowErrors.push(`Столбец ${index}: допустимы текст и числа. Формулы запрещены.`);
      }
    });
    for (const [header, index] of columns) {
      const cell = row.getCell(index);
      if (cell.type === ExcelJS.ValueType.Number && !["Day", "Unit"].includes(header)) {
        rowErrors.push(`${header}: введите текст.`);
      }
      const value = readCellValue(cell, header);
      if (value.length > (limits[header] ?? 1000)) rowErrors.push(`${header}: значение слишком длинное.`);
      if (required.includes(header) && !value) rowErrors.push(`${header}: обязательное поле.`);
      values.set(header, value);
    }
    const get = (header: Header) => values.get(header) ?? "";
    const day = get("Day");
    if (!/^[1-9][0-9]{0,3}$/.test(day)) rowErrors.push("Day: укажите целое число от 1 до 9 999.");
    const cefr = get("CEFR").toUpperCase();
    if (cefr && !/^[ABC][12]$/.test(cefr)) rowErrors.push("CEFR: укажите A1, A2, B1, B2, C1 или C2.");
    for (const header of ["Image", "Audio"] as const) {
      const value = get(header);
      if (value && (!/^https:\/\//i.test(value) || !URL.canParse(value)
        || new URL(value).username || new URL(value).password || /\s/.test(value))) {
        rowErrors.push(`${header}: укажите корректную HTTPS-ссылку.`);
      }
    }
    // Each variant must fit the answer field: the check refuses answers over 250 characters,
    // and a variant is an English word or phrase like Word, so the Word limit applies.
    if (get("Alternative Answers").split("|").some((value) => value.trim().length > (limits.Word ?? 120))) {
      rowErrors.push("Alternative Answers: каждый вариант не длиннее 120 символов.");
    }
    if (!rowErrors.length) {
      const item: VocabularyRow = {
        line, level: get("Level"), unit: get("Unit"), day: Number(day), word: get("Word"),
        translation: get("Translation"), part_of_speech: get("Part of Speech"), definition: get("Definition"),
        example_1: get("Example 1"), example_2: get("Example 2"),
        alternative_answers: [...new Set(get("Alternative Answers").split("|").map((value) => value.trim()).filter(Boolean))],
        image: get("Image"), audio: get("Audio"), word_key: get("Word ID"), sense_key: get("Sense ID"),
        ...(cefr ? { cefr } : {}),
      };
      const identity = JSON.stringify([item.word_key, item.sense_key]);
      const prompt = JSON.stringify([item.level, item.day, item.translation.toLowerCase()]);
      const set = JSON.stringify([item.level, item.day]);
      const previousSense = senses.get(identity);
      const previousPrompt = prompts.get(prompt);
      if (previousSense) rowErrors.push(`Пара Word ID и Sense ID уже указана в строке ${previousSense}.`);
      if (previousPrompt && !previousSense) rowErrors.push(`Перевод совпадает со строкой ${previousPrompt} в том же дне и уровне.`);
      if ((setSizes.get(set) ?? 0) >= 100) rowErrors.push("В одном учебном дне допускается до 100 слов.");
      if (!rowErrors.length) {
        rows.push(item);
        senses.set(identity, line);
        prompts.set(prompt, line);
        setSizes.set(set, (setSizes.get(set) ?? 0) + 1);
      }
    }
    errors.push(...rowErrors.map((error) => `Строка ${line}: ${error}`));
  });
  if (!rows.length && !errors.length) errors.push("Добавьте хотя бы одну строку словаря.");
  return { rows, errors };
}
