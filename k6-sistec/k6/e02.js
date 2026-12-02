import { optionsFor, setupFor, runCase, teardownFor } from './lib/suite.js';

export const options = optionsFor('E02');
export function setup() { return setupFor('E02'); }
export default function (data) { runCase(data); }
export function teardown(data) { teardownFor(data); }
