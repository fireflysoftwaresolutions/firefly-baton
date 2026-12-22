// Add work item (D186): create only. The kind of work picks the item type, and the dialog asks for that type's
// template: its required fields and sections first, the optional ones folded under them. The templates below copy
// contracts/schemas/item-types/*.v1.json (prototype only; the console reads the registry's current versions).
// Load before proto.js, which wires the dialog's validation and its toast.
(() => {
  const templates = {
    research: {title: 'Research', says: 'Answer a question from sources, with findings that cite them.', done: 'Every finding has at least one citation, and every citation passed a fact check.',
      parts: [['Question', 'section', true, 'What do card fees cost small merchants in Italy, from the 2026 price lists?'], ['Scope', 'section', false], ['Sources to use', 'section', false], ['Due', 'date', false]]},
    document: {title: 'Document', says: 'Write or change a document for an audience and a purpose.', done: 'The approved version is recorded with its hash. It needs a peer review and 1 approval.',
      parts: [['Audience', 'text', true], ['Purpose', 'text', true], ['Document', 'uri', false], ['Outline', 'section', false]]},
    analysis: {title: 'Analysis', says: 'Answer a question from documents or data with a stated method.', done: 'The method and its inputs are recorded with their versions. It needs a peer review.',
      parts: [['Question', 'section', true], ['Inputs', 'section', false], ['Method', 'section', false]]},
    data: {title: 'Data', says: 'Change a dataset and record its new version.', done: 'The new dataset version is recorded and passed its validation rules.',
      parts: [['Dataset', 'uri', true], ['Change', 'section', true], ['Validation rules', 'section', true]]},
    review: {title: 'Review', says: 'Review something against criteria.', done: '',
      parts: [['Subject', 'section', true], ['Criteria', 'section', false]]},
    decision: {title: 'Decision', says: 'Decide a question between options.', done: 'The decision is recorded.',
      parts: [['Question', 'section', true], ['Options', 'section', true], ['Recommendation', 'section', false]]},
    deliverable: {title: 'Deliverable', says: 'Something a recipient gets, built on the work.', done: 'The recipient has the approved version. It needs 1 approval by a maintainer.',
      parts: [['Recipient', 'text', true], ['Format', 'choice', true], ['Due', 'date', true], ['Contents', 'section', false]]},
    task: {title: 'Task', says: 'A piece of work with a clear outcome.', done: '', parts: [['Context', 'section', false]]},
    feature: {title: 'Feature', says: 'A change to a product that people can use.', done: '', parts: [['Context', 'section', false], ['Scope', 'section', false]]},
    bug: {title: 'Bug', says: 'Something that does not work as it should.', done: '', parts: [['Symptom', 'section', true], ['Steps to reproduce', 'section', false], ['Expected', 'section', false], ['Actual', 'section', false]]},
    spike: {title: 'Spike', says: 'A time-boxed question to answer before deciding.', done: '', parts: [['Question', 'section', true], ['Timebox', 'text', false]]},
  };
  // Non-code work first (AGENTS.md); software types last.
  const groups = [['Research and writing', ['research', 'document', 'review', 'decision', 'deliverable']], ['Data', ['analysis', 'data']], ['Any work', ['task']], ['Software', ['feature', 'bug', 'spike']]];
  const who = [['nobody', 'Nobody yet', 'It waits in Nobody yet; anyone in EU fee launch can take it.'], ['lea', 'Me, Lea Park', 'It goes on your lane.'], ['team', 'Payments team', 'The first member to take it holds it.'],
    ['ana', 'Ana Ruiz', 'Ana Ruiz is told and finds it in her inbox and on her lane.'], ['ben', 'Ben Okafor', 'Ben Okafor is told and finds it in his inbox and on his lane.'],
    ['cara', 'Cara Lind', 'Cara Lind is told and finds it in her inbox and on her lane.'], ['raj', 'Raj Mehta, away until Jan 6', 'Raj Mehta is away until Jan 6; he finds it in his inbox when he is back.']];
  const id = s => 'ai-' + s.toLowerCase().replace(/[^a-z]+/g, '-');
  const input = ([label, kind, required, value = '']) => {
    const req = required ? ' data-min="1"' : '';
    const opt = required ? '' : ', optional';
    if (kind === 'section') return `<label class="field">${label}${opt}<textarea id="${id(label)}"${req} data-max="20000">${value}</textarea></label>`;
    if (kind === 'date') return `<label class="field">${label}${opt}<input type="date" id="${id(label)}"${req}><span class="hint">Due at 00:00 the next day in Madrid, the project’s time zone</span></label>`;
    if (kind === 'uri') return `<label class="field">${label}${opt}<input type="url" id="${id(label)}"${req} placeholder="https://"><span class="hint">A link to it, such as its SharePoint, Drive or BigQuery address</span></label>`;
    if (kind === 'choice') return `<label class="field">${label}<select id="${id(label)}"><option>Word document</option><option>PDF</option><option>Slides</option><option>Spreadsheet</option></select></label>`;
    return `<label class="field">${label}${opt}<input type="text" id="${id(label)}"${req} data-max="500" value="${value}"></label>`;
  };
  const dlg = document.createElement('dialog');
  dlg.id = 'dlg-item';
  dlg.setAttribute('aria-labelledby', 'ai-t');
  dlg.innerHTML = `<form class="dlg" method="dialog" data-validate>
    <h1 id="ai-t">Add work item to EU fee launch</h1>
    <label class="field">Kind of work<select id="ai-kind">${groups.map(([g, keys]) => `<optgroup label="${g}">${keys.map(k => `<option value="${k}"${k === 'research' ? ' selected' : ''}>${templates[k].title}</option>`).join('')}</optgroup>`).join('')}</select><span class="hint" id="ai-says"></span></label>
    <label class="field">Title<input type="text" id="ai-title" data-min="1" data-max="200" value="IT fees"></label>
    <div class="ai-parts" id="ai-required"></div>
    <details id="ai-more"><summary><svg class="i tw" aria-hidden="true"><use href="#i-chevron-right"/></svg><span></span></summary><div class="ai-parts" id="ai-optional"></div></details>
    <label class="field">Who does it<select id="ai-who">${who.map(([k, l]) => `<option value="${k}">${l}</option>`).join('')}</select><span class="hint" id="ai-who-says"></span></label>
    <div class="ai-row">
      <label class="field">Plan<select id="ai-plan"><option value="plan">EU fee launch plan</option><option value="none">In no plan</option></select></label>
      <label class="field">Milestone<select><option>Pricing proposal, Jan 15</option><option>Public launch, Feb 2</option><option>None</option></select></label>
      <label class="field">Priority<select><option>High</option><option selected>Normal</option><option>Low</option></select></label>
    </div>
    <p class="hint" id="ai-accountable"></p>
    <fieldset class="choice"><legend>Starts in</legend>
      <label class="opt"><input type="radio" name="ai-state" value="Ready" checked><span>Ready</span><span class="explain">On the board now, for someone to start</span></label>
      <label class="opt"><input type="radio" name="ai-state" value="Backlog"><span>Backlog</span><span class="explain">Kept off the board until someone moves it to Ready</span></label>
    </fieldset>
    <div class="actions"><button class="btn" value="cancel">Cancel</button><button class="btn primary" value="go" id="ai-go">Add work item</button></div>
  </form>`;
  document.body.append(dlg);
  const $ = s => dlg.querySelector(s);
  function kind() {
    const t = templates[$('#ai-kind').value];
    $('#ai-says').textContent = t.says + (t.done ? ` Done when: ${t.done.charAt(0).toLowerCase()}${t.done.slice(1)}` : '');
    const req = t.parts.filter(p => p[2]), opt = t.parts.filter(p => !p[2]);
    // Parts both kinds share (Question from Research to Analysis) keep what was typed; the rest goes.
    const kept = Object.fromEntries([...dlg.querySelectorAll('.ai-parts [id]')].map(el => [el.id, el.value]));
    $('#ai-required').innerHTML = req.map(input).join('');
    $('#ai-optional').innerHTML = opt.map(input).join('');
    for (const el of dlg.querySelectorAll('.ai-parts [id]')) if (kept[el.id]) el.value = kept[el.id];
    $('#ai-more').hidden = !opt.length;
    $('#ai-more summary span').textContent = `More from the ${t.title.toLowerCase()} template: ${opt.map(p => p[0]).join(', ')}`;
    $('#ai-go').dataset.requires = ['ai-title', ...req.filter(p => p[1] !== 'choice').map(p => id(p[0]))].join(' ');
    say();
  }
  function say() {
    const w = who.find(x => x[0] === $('#ai-who').value);
    $('#ai-who-says').textContent = w[2];
    $('#ai-accountable').textContent = $('#ai-plan').value === 'plan' ? 'Lea Park answers for it, as the plan’s default accountable. Its owner and its watchers are told.' : 'In no plan, nobody answers for it until someone sets its accountable.';
    const state = dlg.querySelector('[name="ai-state"]:checked').value;
    const title = $('#ai-title').value.trim() || 'the new item';
    const on = w[0] === 'nobody' ? 'with nobody on it yet' : w[0] === 'team' ? 'for the Payments team' : w[0] === 'lea' ? 'on your lane' : `for ${w[1].split(',')[0]}`;
    $('#ai-go').dataset.toast = `Added ${title} to ${state}, ${on}.`;
  }
  dlg.addEventListener('change', e => { if (e.target.id === 'ai-kind') kind(); else say(); });
  dlg.addEventListener('input', e => { if (e.target.id === 'ai-title') say(); });
  kind();
})();
