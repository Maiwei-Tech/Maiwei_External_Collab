// Calendar-only arithmetic: never shift a statistics day through a DST boundary.
export function shiftDay(day: string, amount: number): string {
  const [year, month, date] = day.split("-").map(Number);
  return new Date(Date.UTC(year, month - 1, date + amount))
    .toISOString()
    .slice(0, 10);
}
export function weekStart(day: string): string {
  const weekday = new Date(`${day}T00:00:00Z`).getUTCDay();
  return shiftDay(day, -((weekday + 6) % 7));
}
export function weekLabel(start: string): string {
  return `${start} 至 ${shiftDay(start, 6)}`;
}
