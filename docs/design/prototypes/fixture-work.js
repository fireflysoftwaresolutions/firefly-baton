// The work of EU fee launch (D136) as the work board, the work list and a plan's Who does what read it: a mixed team
// of research, writing, data and software, with each agent named with its person. Fixture data only; the console
// reads getBoard, listItems and getPlanWork (ADR 0044, ADR 0045).
window.WORK = (() => {
  const people = {
    lea: {name: 'Lea Park', ini: 'LP', team: 'Payments', lead: true, can: 'Writing, review', load: [4, 5], you: true,
      agents: [{id: 'lea-cowork', name: 'Claude Cowork', where: 'connector', can: 'Writing, research and review', load: [1, 3]}]},
    ana: {name: 'Ana Ruiz', ini: 'AR', team: 'Payments', can: 'Research, writing', load: [4, 5],
      agents: [{id: 'ana-claude', name: 'Claude', where: 'connector', can: 'Research, writing and review', load: [1, 3]},
        {id: 'ana-code', name: 'Claude Code', where: 'on ana-mbp', can: 'Code, writing and review', load: [0, 3]}]},
    ben: {name: 'Ben Okafor', ini: 'BO', team: 'Payments', can: 'Data analysis, software', load: [3, 5],
      agents: [{id: 'ben-codex', name: 'Codex', where: 'on ben-xps', can: 'Data, code and review', load: [1, 3]}]},
    cara: {name: 'Cara Lind', ini: 'CL', team: 'Ledger', can: 'Software', load: [2, 4],
      agents: [{id: 'cara-code', name: 'Claude Code', where: 'on the web', can: 'Code', load: [1, 2]}]},
    raj: {name: 'Raj Mehta', ini: 'RM', team: 'Ledger', can: 'Software, review', load: [1, 5], away: 'Jan 6',
      agents: [{id: 'raj-code', name: 'Claude Code', where: 'on raj-tp', can: 'Code and review', load: [0, 3]}]},
  };
  const kinds = {
    research: ['Research', 'text-quote'], writing: ['Writing', 'file-type'], analysis: ['Analysis', 'chart-column'], software: ['Software', 'folder-git-2'],
  };
  // who: {person} | {person, agent} | {team} | {} for nobody
  const items = [
    {id: 'RS-ii8vx2k4m9pq', title: 'EU fee benchmarks', kind: 'research', source: 'EU fee benchmarks', state: 'doing', who: {person: 'ana', agent: 'ana-claude'}, steps: '6 of 8', due: 'Jan 9', marks: [['mk-source-changed', 'file-diff', 'Source changed']], lock: 'Ana’s Claude', milestone: 'Pricing proposal', priority: 'High', labels: ['benchmarks', 'de', 'fr']},
    {id: 'RS-ii8w0a1mzk3d', title: 'Interview two DE acquirers', kind: 'research', source: 'EU fee benchmarks', state: 'ready', who: {person: 'ana'}, due: 'Dec 20', overdue: true, milestone: 'Pricing proposal', labels: ['de']},
    {id: 'RS-ii8w0b7qnv5c', title: 'Source review for FR fees', kind: 'research', source: 'EU fee benchmarks', state: 'ready', who: {}, take: 'Ana Ruiz', capability: 'research', milestone: 'Pricing proposal', labels: ['fr']},
    {id: 'RS-ii8w0a9hcn2x', title: 'Desk research', kind: 'research', source: 'EU fee benchmarks', state: 'done', who: {person: 'ana', agent: 'ana-claude'}, marks: [['r-approved', 'badge-check', 'Approved']], evidence: true, milestone: 'Pricing proposal'},
    {id: 'DOC-ii8w0c3fbyxa', title: '3 Fees by country', kind: 'writing', source: 'EU fee report.docx', state: 'doing', who: {person: 'lea', agent: 'lea-cowork'}, due: 'Jan 9', waiting: 'Ben Okafor', lock: 'Lea’s Claude Cowork', milestone: 'Pricing proposal', labels: ['report']},
    {id: 'DOC-ii8w0c8hd2lm', title: '2 Market size', kind: 'writing', source: 'EU fee report.docx', state: 'review', who: {person: 'lea'}, due: 'Jan 7', milestone: 'Pricing proposal', labels: ['report']},
    {id: 'DOC-ii8w0cbx4twn', title: '4 Recommendation', kind: 'writing', source: 'EU fee report.docx', state: 'ready', who: {team: 'payments'}, capability: 'writing', due: 'Jan 14', milestone: 'Pricing proposal', labels: ['report']},
    {id: 'DOC-ii8w0bz1ksqe', title: '1 Summary', kind: 'writing', source: 'EU fee report.docx', state: 'done', who: {person: 'lea'}, evidence: true, marks: [['r-approved', 'badge-check', 'Approved']], milestone: 'Pricing proposal'},
    {id: 'DAT-ii8w0d9kq2re', title: 'EU fee volumes', kind: 'analysis', source: 'sales.orders', key: true, state: 'doing', who: {person: 'ben', agent: 'ben-codex'}, due: 'Jan 8', marks: [['mk-input-changed', 'database-zap', 'Input changed']], lock: 'Ben’s Codex', milestone: 'Pricing proposal', priority: 'High', labels: ['volumes']},
    {id: 'DAT-ii8w0dq7yb4e', title: 'Volume check for NL', kind: 'analysis', source: 'sales.orders', key: true, state: 'doing', who: {person: 'ben'}, due: 'Jan 10', milestone: 'Pricing proposal', labels: ['nl']},
    {id: 'DAT-ii8w0dmw3vxa', title: 'Fee elasticity by segment', kind: 'analysis', source: 'sales.orders', key: true, state: 'backlog', who: {person: 'ben'}, milestone: 'Public launch'},
    {id: 'F-ii8w0f5tz7mo', title: 'Cap EU fees in the fee engine', kind: 'software', source: 'acme/fee-engine', key: true, state: 'blocked', who: {person: 'cara', agent: 'cara-code'}, blocked: 'EU fee volumes', due: 'Jan 15', milestone: 'Public launch', labels: ['caps']},
    {id: 'F-ii8w0g2pk8rt', title: 'Fee caps API docs', kind: 'writing', source: 'acme/fee-engine', key: true, state: 'review', who: {person: 'cara'}, due: 'Jan 16', milestone: 'Public launch'},
    {id: 'F-ii8w0fqy8nb2', title: 'Fee cap tests for DE and NL', kind: 'software', source: 'acme/fee-engine', key: true, state: 'ready', who: {person: 'raj'}, due: 'Jan 12', milestone: 'Public launch', labels: ['caps', 'tests']},
  ];
  const columns = [
    ['backlog', 'Backlog'], ['ready', 'Ready'], ['doing', 'In progress', 3], ['blocked', 'Blocked'], ['review', 'In review'], ['done', 'Done'],
  ];
  const agentOf = who => who.agent && people[who.person].agents.find(a => a.id === who.agent);
  // The mark always names the person: a circle with initials, a square agent badge for an agent, a square for a team.
  const mark = (who, size = 'sm') => {
    if (who.team) return `<span class="team-mark" role="img" aria-label="Payments team">PA</span>`;
    if (!who.person) return `<span class="nobody" role="img" aria-label="Nobody"></span>`;
    const p = people[who.person], a = agentOf(who);
    if (a) return `<span class="agent-mark" role="img" aria-label="${a.name}, working for ${p.name}"><span class="avatar ${size}" aria-hidden="true">${p.ini}</span><svg class="badge" aria-hidden="true"><use href="#i-bot"/></svg></span>`;
    return `<span class="avatar ${size}" role="img" aria-label="${p.name}">${p.ini}</span>`;
  };
  // In text the person comes first: "Ana Ruiz · Claude (connector)".
  const name = who => {
    if (who.team) return 'Payments team';
    if (!who.person) return 'Nobody';
    const p = people[who.person], a = agentOf(who);
    return a ? `${p.name} · ${a.name} (${a.where.replace(/^on /, '')})` : p.name;
  };
  // Counts are of what a screen lists (principle 1). Open means started or not yet started: Ready, In progress,
  // Blocked and In review. Done and Backlog are counted apart, because the board lists Done and hides Backlog.
  const isOpen = it => ['ready', 'doing', 'blocked', 'review'].includes(it.state);
  const count = (list = items) => ({
    open: list.filter(isOpen).length,
    done: list.filter(it => it.state === 'done').length,
    backlog: list.filter(it => it.state === 'backlog').length,
    nobody: list.filter(it => isOpen(it) && !it.who.person).length,
  });
  return {people, kinds, items, columns, mark, name, agentOf, isOpen, count};
})();
