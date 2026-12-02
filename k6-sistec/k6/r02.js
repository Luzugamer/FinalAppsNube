import { optionsFor, setupFor, runCase, teardownFor } from './lib/suite.js';

export const options = optionsFor('R02');
export function setup() { return setupFor('R02'); }
export default function (data) { runCase(data); }
export function teardown(data) { teardownFor(data); }
