import { test } from 'node:test';
import assert from 'node:assert/strict';
import { dayGroup, friendlyWhen, jobRequest, timeLeft } from '../src/state/when.ts';

const now = new Date(2026, 11, 25, 12, 0).getTime();
const at = (day: number, hour = 9) => new Date(2026, 11, day, hour, 0).getTime();

test('dates are said relative to today', () => {
  assert.match(friendlyWhen(at(25), now), /^Today /);
  assert.match(friendlyWhen(at(26), now), /^Tomorrow /);
  assert.match(friendlyWhen(at(24, 23), now), /^Yesterday /);
  assert.equal(friendlyWhen(null, now), '');
  assert.deepEqual([at(25), at(24), at(20), at(1), 0].map(ms => dayGroup(ms, now)), ['Today', 'Yesterday', 'This week', 'Older', 'Older']);
});

test('expiry and job requests are put in words', () => {
  assert.equal(timeLeft(0), 'Expired');
  assert.equal(timeLeft(125000), 'Expires in 2 min');
  assert.equal(jobRequest('Cancel', 'Reminder: stretch \u2014 tomorrow at 9'), 'Cancel the reminder: stretch');
  assert.equal(jobRequest('Pause', 'Report: sales \u2014 every week'), 'Pause the summary: sales');
});
