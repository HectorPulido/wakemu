const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { test } = require('node:test');

class Element {
  constructor(tag) {
    this.tag = tag;
    this.children = [];
    this.dataset = {};
    this.classList = { toggle() {} };
  }
  append(...items) { this.children.push(...items); }
  replaceChildren() { this.children = []; }
  setAttribute(name, value) { this[name] = value; }
  addEventListener(name, handler) { this[name] = handler; }
  focus() {}
  select() {}
  all() { return [this, ...this.children.flatMap(child => child.all())]; }
}

test('tasks appear on an otherwise empty board and a hunt links to its achievement without travelling', () => {
  const elements = new Map();
  const get = id => {
    if (!elements.has(id)) elements.set(id, new Element('div'));
    return elements.get(id);
  };
  const tabs = ['board', 'achievements'].map(tab => {
    const element = new Element('button');
    element.dataset.tab = tab;
    return element;
  });
  const context = {
    document: {
      createElement: tag => new Element(tag),
      createDocumentFragment: () => new Element('fragment'),
      getElementById: get,
      querySelectorAll: () => tabs,
      addEventListener() {},
    },
    location: { pathname: '/player/' },
  };
  const source = fs.readFileSync(path.join(__dirname, '../objectives-service/static/adventures.js'), 'utf8');
  vm.runInNewContext(source.replace(/  start\(\);\n\}\)\(\);\s*$/, '  globalThis.draw = data => renderBoard(snapshot = data);\n})();'), context);
  const dungeon = { key: 'dungeon.90', title: 'Dungeon: Gobball Pastures', achievement_type: 'dungeons' };
  const hunt = { title: 'Gobball hunter', state: 'in_progress', source_hint: 'Dungeon · Gobball Pastures', source_achievement_key: dungeon.key };
  const seed = { title: 'Gobball shepherd', state: 'available', source_hint: 'Harvest seeds from a live Gobball.' };
  const data = { sections: { board: [hunt, seed] } };
  context.draw(data);
  const board = () => get('panel-board').all();
  for (const text of ['Tasks', hunt.title, seed.title, seed.source_hint]) {
    assert.ok(board().some(node => node.textContent === text));
  }
  assert.ok(!board().some(node => node.textContent === 'Your board is clear'));
  assert.equal(board().find(node => node.textContent === hunt.source_hint).tag, 'p');

  data.sections.achievements = [dungeon];
  data.sections.daily = [{ ...hunt, state: 'completed' }];
  context.draw(data);
  const links = board().filter(node => node.textContent === hunt.source_hint);
  assert.equal(links.length, 1);
  assert.equal(links[0].tag, 'button');
  links[0].click();
  assert.equal(get('achievement-search').value, dungeon.title);
  assert.equal(get('panel-achievements').hidden, false);
  assert.ok(get('achievement-results').all().some(node => node.textContent === dungeon.title));
});
