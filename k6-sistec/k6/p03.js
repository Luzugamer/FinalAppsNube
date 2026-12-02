import { optionsFor, setupFor, runCase, teardownFor } from './lib/suite.js';

export const options = optionsFor('P03');
export function setup() { return setupFor('P03'); }
export default function (data) { runCase(data); }
export function teardown(data) { teardownFor(data); }
