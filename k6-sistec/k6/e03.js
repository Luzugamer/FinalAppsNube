import { optionsFor, setupFor, runCase, teardownFor } from './lib/suite.js';

export const options = optionsFor('E03');
export function setup() { return setupFor('E03'); }
export default function (data) { runCase(data); }
export function teardown(data) { teardownFor(data); }
