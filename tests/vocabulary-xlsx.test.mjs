import assert from "node:assert/strict";
import test from "node:test";
import ExcelJS from "exceljs";
import {
  genericVocabularyReadError,
  readVocabulary,
  vocabularyErrorMessage,
  vocabularyHeaders,
  VocabularyValidationError,
} from "../src/server/vocabulary-xlsx.ts";

const baseHeaders = vocabularyHeaders.slice(0, 14);

async function buildWorkbook(rows) {
  const workbook = new ExcelJS.Workbook();
  const sheet = workbook.addWorksheet("Vocabulary");
  sheet.addRow([...baseHeaders]);
  for (const row of rows) sheet.addRow(row);
  return Buffer.from(await workbook.xlsx.writeBuffer());
}

test("Image and Audio hyperlinks use HTTPS target URL while text columns keep display text", async () => {
  const bytes = await buildWorkbook([
    [
      "Beginner",
      "Unit 1",
      1,
      { text: "bank", hyperlink: "https://dictionary.example.test/bank" },
      "берег",
      "noun",
      "",
      "",
      "",
      "",
      { text: "картинка", hyperlink: "https://cdn.example.test/images/bank.png" },
      { text: "аудио", hyperlink: "https://cdn.example.test/audio/bank.mp3" },
      "test-bank",
      "river",
    ],
  ]);

  const result = await readVocabulary(bytes);
  assert.deepEqual(result.errors, []);
  assert.equal(result.rows.length, 1);
  assert.equal(result.rows[0].word, "bank");
  assert.equal(result.rows[0].image, "https://cdn.example.test/images/bank.png");
  assert.equal(result.rows[0].audio, "https://cdn.example.test/audio/bank.mp3");
});

test("Image and Audio hyperlinks with http:// target are rejected with a clear message", async () => {
  const bytes = await buildWorkbook([
    [
      "Beginner",
      "Unit 1",
      1,
      "bank",
      "берег",
      "noun",
      "",
      "",
      "",
      "",
      { text: "https://cdn.example.test/looks-safe.png", hyperlink: "http://cdn.example.test/images/bank.png" },
      { text: "аудио", hyperlink: "http://cdn.example.test/audio/bank.mp3" },
      "test-bank",
      "river",
    ],
  ]);

  const result = await readVocabulary(bytes);
  assert.equal(result.rows.length, 0);
  assert.ok(result.errors.some((error) => error === "Строка 2: Image: укажите корректную HTTPS-ссылку."));
  assert.ok(result.errors.some((error) => error === "Строка 2: Audio: укажите корректную HTTPS-ссылку."));
});

test("plain HTTPS text in Image and Audio is still accepted", async () => {
  const bytes = await buildWorkbook([
    [
      "Beginner",
      "Unit 1",
      1,
      "bank",
      "берег",
      "noun",
      "",
      "",
      "",
      "",
      "https://cdn.example.test/images/plain.jpg",
      "https://cdn.example.test/audio/plain.mp3",
      "test-bank",
      "river",
    ],
  ]);

  const result = await readVocabulary(bytes);
  assert.deepEqual(result.errors, []);
  assert.equal(result.rows.length, 1);
  assert.equal(result.rows[0].image, "https://cdn.example.test/images/plain.jpg");
  assert.equal(result.rows[0].audio, "https://cdn.example.test/audio/plain.mp3");
});

test("validation errors preserve specific Russian messages while unexpected errors stay generic", async () => {
  await assert.rejects(
    readVocabulary(Buffer.alloc(0)),
    (error) => {
      assert.ok(error instanceof VocabularyValidationError);
      assert.equal(vocabularyErrorMessage(error), "Допустим XLSX объёмом до 2 МБ.");
      return true;
    },
  );

  const multiSheet = new ExcelJS.Workbook();
  multiSheet.addWorksheet("One").addRow([...baseHeaders]);
  multiSheet.addWorksheet("Two").addRow([...baseHeaders]);
  const multiSheetBytes = Buffer.from(await multiSheet.xlsx.writeBuffer());
  await assert.rejects(
    readVocabulary(multiSheetBytes),
    (error) => {
      assert.ok(error instanceof VocabularyValidationError);
      assert.equal(vocabularyErrorMessage(error), "Поместите словарь на один лист.");
      return true;
    },
  );

  const oversized = new ExcelJS.Workbook();
  const oversizedSheet = oversized.addWorksheet("Vocabulary");
  oversizedSheet.addRow([...baseHeaders]);
  for (let i = 1; i <= 1001; i++) {
    oversizedSheet.addRow(["Beginner", "Unit 1", 1, `word${i}`, `слово ${i}`, "", "", "", "", "", "", "", `w-${i}`, "s1"]);
  }
  const oversizedBytes = Buffer.from(await oversized.xlsx.writeBuffer());
  await assert.rejects(
    readVocabulary(oversizedBytes),
    (error) => {
      assert.ok(error instanceof VocabularyValidationError);
      assert.equal(vocabularyErrorMessage(error), "Файл должен содержать не более 1 000 строк данных.");
      return true;
    },
  );

  await assert.rejects(
    readVocabulary(Buffer.from("not an xlsx")),
    (error) => {
      assert.ok(!(error instanceof VocabularyValidationError));
      const message = vocabularyErrorMessage(error);
      assert.equal(message, genericVocabularyReadError);
      assert.doesNotMatch(message, /central directory|Error:/i);
      return true;
    },
  );

  const internal = new Error("ENOENT: /internal/secret.xml\n    at secretStack");
  assert.equal(vocabularyErrorMessage(internal), genericVocabularyReadError);
});

test("An alternative answer longer than the answer field allows is rejected at import", async () => {
  const bytes = await buildWorkbook([
    ["Beginner", "Unit 1", 1, "bank", "берег", "noun", "", "", "", `shore|${"x".repeat(121)}`, "", "", "test-bank", "river"],
  ]);
  const result = await readVocabulary(bytes);
  assert.equal(result.rows.length, 0);
  assert.ok(result.errors.some((error) => error.includes("Alternative Answers")), result.errors.join("\n"));
});
