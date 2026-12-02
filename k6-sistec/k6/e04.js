import { optionsFor, setupFor, runCase, teardownFor } from './lib/suite.js';

export const options = optionsFor('E04');
export function setup() { return setupFor('E04'); }
export default function (data) { runCase(data); }
export function teardown(data) { teardownFor(data); }
