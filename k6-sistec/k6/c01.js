import { optionsFor, setupFor, runCase, teardownFor } from './lib/suite.js';

export const options = optionsFor('C01');
export function setup() { return setupFor('C01'); }
export default function (data) { runCase(data); }
export function teardown(data) { teardownFor(data); }
