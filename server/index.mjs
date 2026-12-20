import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const EXCLUDED = new Set(['flow-optimize', 'loop']);
const BASES = ['plugins/deskil/skills', 'plugins/solo/skills'];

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

const plugin = {
  id: 'deskil',
  async setup(ctx) {
    ctx.skill.transform((draft) => {
      for (const skill of collectSkills()) {
        draft.add(skill);
      }
    });
  },
};

export default plugin;
