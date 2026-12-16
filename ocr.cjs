// Local English OCR. Image bytes arrive on stdin and never leave this process.
const { createWorker } = require('tesseract.js');
const { langPath } = require('@tesseract.js-data/eng');

async function main() {
  const chunks = [];
  for await (const chunk of process.stdin) chunks.push(chunk);
  const worker = await createWorker('eng', 1, {
    langPath, gzip: true, cacheMethod: 'none',
    logger: () => {},
    errorHandler: () => {},
  });
  try {
    const psm = process.env.DARK_PATTERN_OCR_PAGE_SEGMENT_MODE;
    const parameters = psm && /^\d+$/.test(psm) ? { tessedit_pageseg_mode: psm } : {};
    const { data } = await worker.recognize(Buffer.concat(chunks), parameters, { tsv: true, text: true });
    process.stdout.write(JSON.stringify({ tsv: data.tsv, text: data.text }));
  } finally {
    await worker.terminate();
  }
}
main().catch(err => { process.stderr.write(String(err)); process.exitCode = 1; });
