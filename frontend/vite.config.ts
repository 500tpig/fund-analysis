import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath, URL } from 'node:url'
import { defineConfig, type Plugin } from 'vite'
import vue from '@vitejs/plugin-vue'
import tailwindcss from '@tailwindcss/vite'

const DAILY_REPORT_ID_RE = /^\d{4}-\d{2}-\d{2}-daily$/

function dailyReportDevPlugin(): Plugin {
  const frontendDir = fileURLToPath(new URL('.', import.meta.url))
  const allowedReportsRoot = path.resolve(frontendDir, '..', 'data', 'reports')

  return {
    name: 'fundpilot-daily-report-dev-loader',
    apply: 'serve',
    configureServer(server) {
      server.middlewares.use('/__dev/daily-reports', (req, res, next) => {
        if (req.method !== 'GET') {
          res.statusCode = 405
          res.setHeader('Cache-Control', 'no-store')
          res.end('Method Not Allowed')
          return
        }

        const rawUrl = (req.url ?? '/').split('?')[0]
        res.setHeader('Cache-Control', 'no-store')
        res.setHeader('Content-Type', 'application/json; charset=utf-8')

        if (!fs.existsSync(allowedReportsRoot)) {
          res.statusCode = 200
          res.end(JSON.stringify({ reports: [] }))
          return
        }

        const realRoot = fs.realpathSync(allowedReportsRoot)

        if (rawUrl === '/' || rawUrl === '') {
          try {
            const entries = fs.readdirSync(realRoot, { withFileTypes: true })
            const reports = entries
              .filter((entry) => entry.isDirectory() && DAILY_REPORT_ID_RE.test(entry.name))
              .map((entry) => {
                const reportFile = path.join(realRoot, entry.name, 'report.json')
                if (!fs.existsSync(reportFile)) return null
                const realFile = fs.realpathSync(reportFile)
                if (!realFile.startsWith(`${realRoot}${path.sep}`)) return null
                const stat = fs.statSync(realFile)
                return {
                  id: entry.name,
                  reportDate: entry.name.slice(0, 10),
                  updatedAt: stat.mtime.toISOString(),
                }
              })
              .filter((item): item is { id: string; reportDate: string; updatedAt: string } => item !== null)
              .sort((a, b) => b.id.localeCompare(a.id))

            res.statusCode = 200
            res.end(JSON.stringify({ reports }))
          } catch {
            res.statusCode = 500
            res.end(JSON.stringify({ error: '读取日报目录失败' }))
          }
          return
        }

        const requestedId = decodeURIComponent(rawUrl.replace(/^\/+/, ''))
        if (!DAILY_REPORT_ID_RE.test(requestedId)) {
          res.statusCode = 403
          res.end(JSON.stringify({ error: '仅允许访问受限日报目录' }))
          return
        }

        const candidate = path.join(realRoot, requestedId, 'report.json')
        if (!fs.existsSync(candidate)) {
          res.statusCode = 404
          res.end(JSON.stringify({ error: '日报文件不存在' }))
          return
        }

        try {
          const realFile = fs.realpathSync(candidate)
          if (!realFile.startsWith(`${realRoot}${path.sep}`)) {
            res.statusCode = 403
            res.end(JSON.stringify({ error: '文件路径超出授权目录' }))
            return
          }
          const content = fs.readFileSync(realFile, 'utf8')
          res.statusCode = 200
          res.end(content)
        } catch {
          res.statusCode = 500
          res.end(JSON.stringify({ error: '读取日报文件失败' }))
        }
        void next
      })
    },
  }
}

export default defineConfig({
  plugins: [tailwindcss(), vue(), dailyReportDevPlugin()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8765',
        changeOrigin: false,
      },
    },
  },
})
