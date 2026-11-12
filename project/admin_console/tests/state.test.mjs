import test from 'node:test';
import assert from 'node:assert/strict';
import { ViewState, canCancel } from '../static/state.mjs';

test('project changes invalidate late polling results', () => {
  const state = new ViewState();
  state.select('a');
  const token = state.ticket();
  state.select('b');
  assert.equal(state.accept(token), false);
  assert.equal(state.accept(state.ticket()), true);
});

test('terminal jobs cannot be cancelled again', () => {
  assert.equal(canCancel('running'), true);
  assert.equal(canCancel('queued'), true);
  assert.equal(canCancel('cancelling'), false);
  assert.equal(canCancel('succeeded'), false);
  assert.equal(canCancel('interrupted'), false);
});
