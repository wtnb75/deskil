import { execFile } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
import { FlowProgress } from '../rpc/index.mjs';

const execFileAsync = promisify(execFile);
const SESSION_ID = /^[A-Za-z0-9_-]+$/;
const PROGRESS_TIMEOUT = 30_000;

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const EXCLUDED = new Set(['flow-optimize']);
const BASES = ['plugins/deskil/skills', 'plugins/solo/skills'];
const SOLO_BASE = 'plugins/solo/skills';

// The loop merges unattended and opencode ignores `allowed-tools`, so its agents
// deny these commands. `deskil solo` runs git and gh itself, not through the shell tool.
const LOOP_DENY = [
  { action: 'shell', resource: 'gh *', effect: 'deny' },
  { action: 'shell', resource: 'git *push*', effect: 'deny' },
];
// Workers can neither ask the user nor delegate, and only the loop itself merges.
const WORKER_DENY = [
  { action: 'shell', resource: 'deskil solo merge*', effect: 'deny' },
  { action: 'shell', resource: 'deskil solo publish*', effect: 'deny' },
  { action: 'shell', resource: 'deskil solo -C* merge*', effect: 'deny' },
  { action: 'shell', resource: 'deskil solo -C* publish*', effect: 'deny' },
  // `review-signals --run` can record a `skip`, which permits the real merge
  { action: 'shell', resource: 'deskil solo review-signals*', effect: 'deny' },
  { action: 'shell', resource: 'deskil solo -C* review-signals*', effect: 'deny' },
  // the loop's record and steps belong to the parent session
  { action: 'shell', resource: 'deskil solo loop*', effect: 'deny' },
  // spelled out: `-C* loop*` would also match `security-signals --mode loop`
  ...['start', 'next', 'fail', 'note', 'report', 'mode', 'finish', 'worktree', 'review-state'].map((command) => ({
    action: 'shell',
    resource: `deskil solo -C* loop ${command}*`,
    effect: 'deny',
  })),
  { action: 'question', resource: '*', effect: 'deny' },
  { action: 'subagent', resource: '*', effect: 'deny' },
];
const WORKERS = ['impl-worker', 'fix-worker', 'wiki-worker'];

function parseFrontmatter(text) {
  const lines = text.split(/\r?\n/);
  if (lines[0] !== '---') return {};
  const end = lines.indexOf('---', 1);
  if (end === -1) return {};
  const fm = {};
  for (const line of lines.slice(1, end)) {
    const i = line.indexOf(': ');
    if (i !== -1) fm[line.slice(0, i)] = line.slice(i + 2);
  }
  return fm;
}

function collectSkills() {
  const skills = [];
  for (const base of BASES) {
    const dir = path.join(ROOT, base);
    const prefix = base === SOLO_BASE ? 'solo-' : '';
    for (const name of fs.readdirSync(dir).sort()) {
      if (EXCLUDED.has(name)) continue;
      const skillMd = path.join(dir, name, 'SKILL.md');
      if (!fs.existsSync(skillMd)) continue;
      const content = fs.readFileSync(skillMd, 'utf8');
      const fm = parseFrontmatter(content);
      skills.push({
        id: `${prefix}${name}`,
        name: fm.name || name,
        description: fm.description || '',
        path: skillMd,
        content,
      });
    }
  }
  return skills;
}

function collectAgents() {
  const agents = [
    {
      id: 'solo-loop',
      mode: 'primary',
      description: 'Run the solo loop with gh and git push denied',
      permissions: LOOP_DENY,
    },
  ];
  for (const name of WORKERS) {
    const text = fs.readFileSync(path.join(ROOT, 'plugins/solo/agents', `${name}.md`), 'utf8');
    agents.push({
      id: `solo:${name}`,
      mode: 'subagent',
      description: parseFrontmatter(text).description || '',
      system: text.replace(/^---\r?\n[\s\S]*?\r?\n---\r?\n/, '').trim(),
      permissions: [...LOOP_DENY, ...WORKER_DENY],
    });
  }
  return agents;
}

async function readProgress(sessionID, cwd, signal) {
  try {
    const { stdout } = await execFileAsync(
      'deskil',
      ['flow', 'progress', '--session', sessionID, '--json'],
      { cwd, signal, timeout: PROGRESS_TIMEOUT, maxBuffer: 8 * 1024 * 1024 },
    );
    const data = JSON.parse(stdout);
    return Array.isArray(data?.runs) ? data.runs : [];
  } catch (error) {
    const detail = error instanceof Error ? error.message : String(error);
    throw new Error(`deskil flow progress --session ${sessionID} failed: ${detail}`);
  }
}

function progressHandler(cwd) {
  return async (input, context = {}) => {
    const sessionIDs = Array.isArray(input?.sessionIDs) ? input.sessionIDs : [];
    const runs = [];
    const seen = new Set();
    for (const sessionID of sessionIDs) {
      if (typeof sessionID !== 'string' || !SESSION_ID.test(sessionID)) continue;
      const found = await readProgress(sessionID, cwd, context.signal);
      for (const run of found) {
        if (!run || typeof run !== 'object') continue;
        if (typeof run.run_id === 'string') {
          if (seen.has(run.run_id)) continue;
          seen.add(run.run_id);
        }
        runs.push(run);
      }
    }
    return { schema: 1, runs };
  };
}

const plugin = {
  id: 'deskil',
  async setup(ctx) {
    const cwd = ctx.location?.directory ?? process.cwd();
    if (ctx.rpc?.register) {
      await ctx.rpc.register(FlowProgress, { progress: progressHandler(cwd) });
    }
    ctx.skill.transform((draft) => {
      for (const skill of collectSkills()) {
        draft.add(skill);
      }
    });
    ctx.agent.transform((draft) => {
      for (const { id, permissions, ...fields } of collectAgents()) {
        draft.update(id, (agent) => {
          Object.assign(agent, fields);
          agent.permissions.push(...permissions.map((rule) => ({ ...rule })));
        });
      }
    });
  },
};

export default plugin;
