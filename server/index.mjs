import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const EXCLUDED = new Set(['flow-optimize']);
const BASES = ['plugins/deskil/skills', 'plugins/solo/skills'];

// The loop merges unattended and opencode ignores `allowed-tools`, so its agents
// deny these commands. `deskil solo` runs git and gh itself, not through the shell tool.
const LOOP_DENY = [
  { action: 'shell', resource: 'gh *', effect: 'deny' },
  { action: 'shell', resource: 'git *push*', effect: 'deny' },
];
// Workers can neither ask the user nor delegate.
const WORKER_DENY = [
  { action: 'question', resource: '*', effect: 'deny' },
  { action: 'subagent', resource: '*', effect: 'deny' },
];
const WORKERS = ['impl-worker', 'wiki-worker'];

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
    for (const name of fs.readdirSync(dir).sort()) {
      if (EXCLUDED.has(name)) continue;
      const skillMd = path.join(dir, name, 'SKILL.md');
      if (!fs.existsSync(skillMd)) continue;
      const content = fs.readFileSync(skillMd, 'utf8');
      const fm = parseFrontmatter(content);
      skills.push({
        id: name,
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

const plugin = {
  id: 'deskil',
  async setup(ctx) {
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
