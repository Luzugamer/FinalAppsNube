import { optionsFor, setupFor, runCase, teardownFor } from './lib/suite.js';

export const options = optionsFor('P01');
export function setup() { return setupFor('P01'); }
export default function (data) { runCase(data); }
export function teardown(data) { teardownFor(data); }
