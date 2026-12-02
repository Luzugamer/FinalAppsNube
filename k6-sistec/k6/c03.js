import { optionsFor, setupFor, runCase, teardownFor } from './lib/suite.js';

export const options = optionsFor('C03');
export function setup() { return setupFor('C03'); }
export default function (data) { runCase(data); }
export function teardown(data) { teardownFor(data); }
