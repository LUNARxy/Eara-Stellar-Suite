/**
 * Network icon gate for the transaction links (OP-1: the investor activity and
 * portfolio tables used to render the Polygon/Matic logo).
 *
 * The explorer links point at Stellar (`VUE_APP_SCAN_URL` is a stellar.expert
 * URL), so the icon that decorates them must be the Stellar mark. The Polygon
 * asset is a leftover from the pre-Stellar fork; it is also a network claim, so
 * it is not a cosmetic issue.
 *
 * Static source scan, same approach as `cspStyleSurface.test.ts`: no bundler and
 * no Vue runtime, just the files on disk.
 */
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import path from 'node:path'
import { describe, it } from 'node:test'

const APP_ROOT = path.resolve(__dirname, '..', '..')
const SRC_ROOT = path.join(APP_ROOT, 'src')

// `matic` alone is too loose in Spanish/English prose ("automático"), so the
// gate keys on the asset name and its variants.
const POLYGON_ASSET = /polygon-matic|polygon\.svg|polygon-logo|matic-icon/i
const STELLAR_ASSET = '@/assets/img/stellar-icon.svg'

function walk(dir: string): string[] {
  const out: string[] = []
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name)
    if (entry.isDirectory()) {
      out.push(...walk(full))
    } else if (entry.isFile()) {
      out.push(full)
    }
  }
  return out
}

function relative(file: string): string {
  return path.relative(APP_ROOT, file)
}

/** Source files that can reference a bundled asset. */
function componentFiles(): string[] {
  return walk(SRC_ROOT).filter((file) => /\.(vue|ts)$/i.test(file))
}

describe('transaction link network icon', () => {
  it('keeps the Polygon/Matic logo out of the app source', () => {
    const offenders = componentFiles().filter((file) =>
      POLYGON_ASSET.test(readFileSync(file, 'utf8'))
    )
    assert.deepEqual(
      offenders.map(relative),
      [],
      `Polygon/Matic references found in:\n${offenders.map(relative).join('\n')}`
    )
  })

  it('decorates the activity and portfolio transaction links with the Stellar icon', () => {
    for (const file of [
      path.join(SRC_ROOT, 'components', 'TableActivity.vue'),
      path.join(SRC_ROOT, 'views', 'InvestDetailView.vue')
    ]) {
      const source = readFileSync(file, 'utf8')
      assert.ok(
        source.includes(STELLAR_ASSET),
        `${relative(file)} should render ${STELLAR_ASSET}`
      )
      assert.ok(
        source.includes(":alt=\"$t('views.Ver transacción en Stellar')\""),
        `${relative(file)} should label the icon for assistive technology`
      )
    }
  })

  it('ships the Stellar asset itself', () => {
    const svg = readFileSync(path.join(SRC_ROOT, 'assets', 'img', 'stellar-icon.svg'), 'utf8')
    assert.match(svg, /<svg\b/)
    assert.match(svg, /viewBox="0 0 24 24"/)
  })
})
