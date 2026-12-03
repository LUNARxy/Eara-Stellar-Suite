/**
 * CSV export escaping tests (security-hardening 11.2).
 *
 * The export serialises records straight from the API payload; it never reads
 * the rendered table. These tests pin the escaping rules for commas, quotes,
 * line breaks and markup, and re-parse the output to prove the data survives.
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { buildCsv, escapeCsvField } from '../src/services/csv'

/**
 * Minimal RFC 4180 reader used only by the tests, so an assertion can prove the
 * generated document is parseable instead of merely looking right.
 */
function parseCsv(csv: string, separator = ','): string[][] {
  const rows: string[][] = []
  let row: string[] = []
  let field = ''
  let quoted = false

  for (let i = 0; i < csv.length; i++) {
    const char = csv[i]
    if (quoted) {
      if (char !== '"') {
        field += char
        continue
      }
      if (csv[i + 1] === '"') {
        field += '"'
        i++
      } else {
        quoted = false
      }
    } else if (char === '"') {
      quoted = true
    } else if (char === separator) {
      row.push(field)
      field = ''
    } else if (char === '\n') {
      row.push(field)
      rows.push(row)
      row = []
      field = ''
    } else {
      field += char
    }
  }

  row.push(field)
  rows.push(row)
  return rows
}

describe('escapeCsvField', () => {
  it('leaves plain values untouched', () => {
    assert.equal(escapeCsvField('Inversor'), 'Inversor')
    assert.equal(escapeCsvField('Acciones Serie A'), 'Acciones Serie A')
  })

  it('quotes a field containing the separator', () => {
    assert.equal(escapeCsvField('García, Ana'), '"García, Ana"')
  })

  it('quotes and doubles embedded double quotes', () => {
    assert.equal(escapeCsvField('O"Brien'), '"O""Brien"')
    assert.equal(escapeCsvField('12" tablet'), '"12"" tablet"')
  })

  it('quotes and preserves line breaks inside a field', () => {
    assert.equal(escapeCsvField('linea 1\nlinea 2'), '"linea 1\nlinea 2"')
    assert.equal(escapeCsvField('linea 1\r\nlinea 2'), '"linea 1\r\nlinea 2"')
  })

  it('keeps markup as literal data, never escaping or interpreting it', () => {
    const img = '<img src=x onerror="alert(1)">'
    assert.equal(escapeCsvField(img), '"<img src=x onerror=""alert(1)"">"')

    const script = '<script>alert(2)</script>'
    assert.equal(escapeCsvField(script), script)
    assert.doesNotMatch(escapeCsvField(script), /&lt;|&gt;|&amp;/)
  })

  it('quotes fields with leading or trailing whitespace', () => {
    assert.equal(escapeCsvField(' Ana'), '" Ana"')
    assert.equal(escapeCsvField('Ana '), '"Ana "')
  })

  it('serialises non-string scalars and empty values', () => {
    assert.equal(escapeCsvField(1234.5), '1234.5')
    assert.equal(escapeCsvField(0), '0')
    assert.equal(escapeCsvField(false), 'false')
    assert.equal(escapeCsvField(null), '')
    assert.equal(escapeCsvField(undefined), '')
  })

  it('respects a custom separator', () => {
    assert.equal(escapeCsvField('a;b', ';'), '"a;b"')
    assert.equal(escapeCsvField('a,b', ';'), 'a,b')
  })
})

describe('buildCsv', () => {
  const header = ['Email', 'Nombre', 'Apellidos', 'Valor', 'Concepto', 'BIC', 'IBAN']

  it('writes a header and one row per record, joined by newlines', () => {
    const csv = buildCsv([header, ['a@b.c', 'Ana', 'García', '10$', 'WL_7', 'BIC1', 'ES00']])

    assert.equal(
      csv,
      'Email,Nombre,Apellidos,Valor,Concepto,BIC,IBAN\na@b.c,Ana,García,10$,WL_7,BIC1,ES00'
    )
    assert.equal(csv.endsWith('\n'), false)
  })

  it('keeps a field newline inside its cell instead of splitting the record', () => {
    const csv = buildCsv([header, ['a@b.c', 'Ana\nMaría', 'García', '10$', 'WL_7', 'BIC1', 'ES00']])
    const rows = parseCsv(csv)

    assert.equal(rows.length, 2)
    assert.equal(rows[1].length, 7)
    assert.equal(rows[1][1], 'Ana\nMaría')
  })

  it('round-trips commas, quotes, line breaks and markup as data', () => {
    const record = [
      '<img src=x onerror=alert(1)>@example.com',
      '<script>alert(2)</script>',
      'O"Brien, "Jr"',
      '1.234,56$',
      'WL_7',
      'CAIXESBBXXX',
      'ES91 2100 0418 4502 0005 1332',
    ]
    const rows = parseCsv(buildCsv([header, record]))

    assert.equal(rows.length, 2)
    assert.deepEqual(rows[1], record)
    // The payload is data: it is quoted where required and never HTML-escaped.
    assert.ok(rows[1][0].startsWith('<img'))
    assert.doesNotMatch(rows[1][0], /&lt;|&quot;/)
  })

  it('handles empty rows and empty cells without inventing markup', () => {
    assert.equal(buildCsv([]), '')
    assert.equal(buildCsv([[]]), '')
    assert.equal(buildCsv([['', '', '']]), ',,')
  })
})
