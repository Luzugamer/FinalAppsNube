import { optionsFor, setupFor, runCase, teardownFor } from './lib/suite.js';

export const options = optionsFor('C04');
export function setup() { return setupFor('C04'); }
export default function (data) { runCase(data); }
export function teardown(data) { teardownFor(data); }
