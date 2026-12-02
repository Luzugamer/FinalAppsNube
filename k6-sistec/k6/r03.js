import { optionsFor, setupFor, runCase, teardownFor } from './lib/suite.js';

export const options = optionsFor('R03');
export function setup() { return setupFor('R03'); }
export default function (data) { runCase(data); }
export function teardown(data) { teardownFor(data); }
