import { build } from 'esbuild'
import { readFileSync, writeFileSync, mkdirSync } from 'node:fs'

const result = await build({
  entryPoints: ['preview.tsx'],
  bundle: true,
  write: false,
  minify: true,
  define: { 'process.env.NODE_ENV': '"production"' },
  legalComments: 'inline',
})
const css = ['style.css', 'dashboard.css'].map((path) => readFileSync(path, 'utf8')).join('\n')
mkdirSync('dist', { recursive: true })
writeFileSync(
  'dist/LARIX-IoT.html',
  `<!doctype html><html lang="ko"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>LARIX · 전시관 시연</title><style>${css}</style></head><body style="margin:0">
<div id="root"></div><script>${result.outputFiles[0].text.replaceAll('</script', '<\\/script')}</script></body></html>`,
)
