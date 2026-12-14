// Run Vite with a project-local TEMP directory.
//
// esbuild writes transform inputs larger than 1 MB to a temporary file and removes it
// afterwards. On some Windows setups the system TEMP directory (or an antivirus scanner)
// keeps that file locked, so the cleanup fails with "Access is denied" even though the
// build itself succeeded. Keeping temp files inside node_modules avoids that machine-level
// lock without changing Vite or esbuild.
import { spawnSync } from 'node:child_process'
import { mkdirSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = dirname(fileURLToPath(import.meta.url))
const temp = resolve(root, 'node_modules', '.cache', 'esbuild-temp')
mkdirSync(temp, { recursive: true })

const vite = resolve(root, 'node_modules', 'vite', 'bin', 'vite.js')
const result = spawnSync(process.execPath, [vite, 'build', ...process.argv.slice(2)], {
  cwd: root,
  env: { ...process.env, TEMP: temp, TMP: temp, TMPDIR: temp },
  stdio: 'inherit'
})

if (result.error) throw result.error
process.exit(result.status ?? 1)
