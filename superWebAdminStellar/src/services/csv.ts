/**
 * CSV serialisation for administrator exports.
 *
 * Records are treated strictly as data: a field keeps its own commas, quotes,
 * line breaks and markup, and escaping never interprets any of it. Nothing here
 * builds DOM nodes from record content; `downloadCsv` only uses an `<a>` element
 * as the download trigger.
 */

export type CsvValue = string | number | boolean | null | undefined
export type CsvRow = ReadonlyArray<CsvValue>

/** Characters that force RFC 4180 quoting regardless of the separator. */
const QUOTE_REQUIRED = /["\r\n]/

/**
 * Serialise a single field.
 *
 * A field is quoted when it contains the separator, a double quote or a line
 * break, or when it starts/ends with whitespace (spreadsheet tools would
 * otherwise trim it). Embedded quotes are doubled, per RFC 4180.
 */
export function escapeCsvField(value: CsvValue, separator = ','): string {
  if (value === null || value === undefined) return ''
  const text = typeof value === 'string' ? value : String(value)
  const needsQuotes =
    text.includes(separator) ||
    QUOTE_REQUIRED.test(text) ||
    /^\s/.test(text) ||
    /\s$/.test(text)

  if (!needsQuotes) return text
  return '"' + text.replace(/"/g, '""') + '"'
}

/** Serialise rows into a CSV document separated by `separator`. */
export function buildCsv(rows: ReadonlyArray<CsvRow>, separator = ','): string {
  return rows
    .map((row) => row.map((cell) => escapeCsvField(cell, separator)).join(separator))
    .join('\n')
}

/** Build the CSV string and hand it to the browser as a file download. */
export function downloadCsv(
  rows: ReadonlyArray<CsvRow>,
  filename: string,
  separator = ','
): void {
  const blob = new Blob([buildCsv(rows, separator)], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)

  const link = document.createElement('a')
  link.style.display = 'none'
  link.href = url
  link.setAttribute('download', filename)
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)

  URL.revokeObjectURL(url)
}
