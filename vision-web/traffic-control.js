'use strict';
// Presentation only: decisions come from the recorded Python controller.
function trafficControlState(frames, index) {
  if (!frames.length) return null;
  index = Math.max(0, Math.min(index, frames.length - 1));
  const f = frames[index], d = f.decision;
  let first = index;
  while (first > 0 && frames[first - 1].decision.stage === d.stage && frames[first - 1].decision.group === d.group) first--;
  const elapsed = Math.max(0, f.time_s - frames[first].time_s);
  const colours = Object.fromEntries(['NS', 'EW'].map(group => [group,
    d.stage === 'ALL_RED' || d.group !== group ? 'red' : d.stage === 'YELLOW' ? 'yellow' : 'green']));
  const sum = arms => arms.some(a => f.queues[a] === null) ? null : arms.reduce((n, a) => n + f.queues[a], 0);
  const ns = sum(['N', 'S']), ew = sum(['E', 'W']);
  const title = d.stage === 'ALL_RED' ? 'Both directions are red.' :
    `${d.group === 'NS' ? 'North–south' : 'East–west'} is ${d.stage === 'YELLOW' ? 'clearing on yellow' : 'green'}.`;
  const reasons = {
    minimum_green: 'Keep green for at least 10 seconds before considering a change.',
    higher_opposing_queue: 'The opposing smoothed queue exceeded the current queue plus the 2-vehicle threshold. Start a safe transition.',
    maximum_green: 'The 45-second green limit was reached. Start a safe transition.',
    yellow_clearance: 'Hold yellow for 3 seconds before all-red.',
    yellow_complete: 'Yellow finished. Hold both directions red for 2 seconds.',
    all_red_clearance: 'Both directions stay red while the clearance interval finishes.',
    all_red_complete: 'Clearance finished. The other direction receives green.',
    hold: 'Keep the current green: the controller has no switching request yet.',
    fallback_cycle: 'Missing camera coverage: follow the fixed fallback cycle.'
  };
  let timing;
  if (d.stage === 'YELLOW') timing = `${Math.max(0, 3 - elapsed).toFixed(1)} s until all-red`;
  else if (d.stage === 'ALL_RED') timing = `${Math.max(0, 2 - elapsed).toFixed(1)} s until opposing green`;
  else if (elapsed < 10) timing = `${(10 - elapsed).toFixed(1)} s of minimum green remaining`;
  else timing = `Switching is eligible · ${(Math.max(0, 45 - elapsed)).toFixed(1)} s to maximum green`;
  return { colours, ns, ew, title, timing, elapsed,
    reason: reasons[d.reason] || d.reason.replaceAll('_', ' '),
    mode: d.mode === 'ADAPTIVE' ? 'Adaptive · measured queue proxies' : 'Fixed fallback · incomplete observations' };
}
if (typeof module !== 'undefined' && module.exports) module.exports = { trafficControlState };
