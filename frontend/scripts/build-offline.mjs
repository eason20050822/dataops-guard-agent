import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { resolve } from 'node:path'
import { unzipSync, zipSync } from 'fflate'
import { build } from 'vite'

const root = resolve(import.meta.dirname, '..')
const read = (path) => readFile(resolve(root, path), 'utf8')

// Use the same entry, routes and production transforms as Pages. Keep dist untouched.
const { output } = await build({
  root,
  mode: 'offline',
  logLevel: 'warn',
  build: {
    write: false,
    copyPublicDir: false,
    assetsInlineLimit: Number.MAX_SAFE_INTEGER,
    cssCodeSplit: false,
    modulePreload: false,
    license: { fileName: 'licenses.md' },
    rolldownOptions: { output: { codeSplitting: false } },
  },
})

const entry = output.find((file) => file.type === 'chunk' && file.isEntry)
const style = output.find((file) => file.fileName.endsWith('.css'))
const page = output.find((file) => file.fileName === 'index.html')
const licenses = output.find((file) => file.fileName === 'licenses.md')
assert(entry && style && page && licenses && output.length === 4, 'Unexpected external asset')
assert.deepEqual([...entry.imports, ...entry.dynamicImports], [], 'Unbundled JavaScript')
assert.doesNotMatch(style.source, /@import\b|<\/style/i)
for (const [, url] of style.source.matchAll(/url\(\s*["']?([^"')]+)/gi)) {
  assert.match(url, /^(data:|#)/, 'Unbundled CSS asset')
}

// Only published recordings belong here. Never let a captured question close a script tag.
const records = []
for (const name of ['demo', 'library', 'eval', 'conversations', 'real-llm', 'contracts', 'v3']) {
  const data = JSON.parse(await read(`public/data/${name}.json`))
  const json = JSON.stringify(data).replaceAll('<', '\\u003c')
  records.push(`<script type="application/json" id="replay-${name}">${json}</script>`)
}
const notices = (await read('../LICENSE')) + '\n' + licenses.source
records.push(
  `<pre hidden id="notices">${notices.replaceAll('&', '&amp;').replaceAll('<', '&lt;')}</pre>`,
)

const logo =
  'data:image/svg+xml;base64,' + (await readFile(resolve(root, 'public/guard.svg'), 'base64'))
const js = entry.code.replaceAll('./guard.svg', logo).replace(/<(?=\/?script\b|!--)/gi, '\\x3c')
const digest = createHash('sha256').update(js).digest('base64')
const policy = `default-src 'none'; script-src 'sha256-${digest}'; style-src 'unsafe-inline'; img-src data:; font-src data:; connect-src 'none'; base-uri 'none'; form-action 'none'`
const inline = new Map([
  ['./guard.svg', `<link rel="icon" type="image/svg+xml" href="${logo}" />`],
  ['./' + style.fileName, `<style>${style.source}</style>`],
  ['./' + entry.fileName, `<script type="module">${js}</script>`],
])

// Replacement callbacks preserve literal $ sequences in the bundle and SQL.
const html = page.source
  .replace(
    '<head>',
    () => `<head>\n    <meta http-equiv="Content-Security-Policy" content="${policy}">`,
  )
  .replace(/<script\b[^>]*>\s*<\/script>|<link\b[^>]*>/gi, (tag) => {
    const src = tag.match(/\b(?:href|src)=["']([^"']+)["']/i)?.[1]
    const embedded = inline.get(src)
    assert(embedded, 'Unexpected dependency: ' + tag)
    inline.delete(src)
    return embedded
  })
  .replace('</body>', () => records.join('\n') + '\n  </body>')
assert.equal(inline.size, 0, 'Missing script, stylesheet or icon')
assert(html.includes(policy) && html.includes('id="replay-eval"'), 'Incomplete HTML shell')

// Store one portable document. Use the ZIP epoch for reproducible headers,
// independent of the build host. Measurement times live in the JSON records.
const name = 'DataOps-GuardAgent.html'
const bytes = Buffer.from(html, 'utf8')
const zip = zipSync({ [name]: bytes }, { level: 9, mtime: new Date(1980, 0, 1) })
const unpacked = unzipSync(zip)
assert.deepEqual(Object.keys(unpacked), [name])
assert(bytes.equals(unpacked[name]), 'ZIP differs from the verified HTML')
for (const path of ['standalone', '../standalone']) {
  const dir = resolve(root, path)
  await mkdir(dir, { recursive: true })
  await writeFile(resolve(dir, name), bytes)
  await writeFile(resolve(dir, 'DataOps-GuardAgent.zip'), zip)
}
console.log(`standalone/${name}  ${bytes.length} bytes · ZIP ${zip.length} bytes`)
