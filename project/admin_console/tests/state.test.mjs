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

test('refresh keeps loaded historical pages and replaces current status', () => {
  const state = new ViewState(); state.select('a');
  state.mergeJobs([{id:'new',sequence:3,status:'running'}]);
  state.mergeJobs([{id:'old',sequence:1,status:'failed'}]);
  const result = state.mergeJobs([{id:'new',sequence:3,status:'succeeded'}]);
  assert.deepEqual(result.map(j=>j.id), ['new','old']);
  assert.equal(result[0].status,'succeeded');
  state.select('b'); assert.equal(state.jobs.size,0);
});
