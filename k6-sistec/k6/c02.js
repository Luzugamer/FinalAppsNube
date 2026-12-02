import { optionsFor, setupFor, runCase, teardownFor } from './lib/suite.js';

export const options = optionsFor('C02');
export function setup() { return setupFor('C02'); }
export default function (data) { runCase(data); }
export function teardown(data) { teardownFor(data); }
