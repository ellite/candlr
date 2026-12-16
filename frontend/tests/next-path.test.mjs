import assert from 'node:assert/strict';
import { test } from 'node:test';
import { nextPath } from '../src/lib/nextPath.ts';

test('login return paths stay on the same installation', () => {
  for (const raw of [null, '', 'https://evil.example', '//evil.example', '/\\evil.example', '/\n/evil.example']) {
    assert.equal(nextPath(raw), '/');
  }
  assert.equal(nextPath('/connect?code=ABCDE-FGHIJ'), '/connect?code=ABCDE-FGHIJ');
  assert.equal(nextPath('/events?open=1#detail'), '/events?open=1#detail');
});
