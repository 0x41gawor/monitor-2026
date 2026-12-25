// A run date is a plain day, so it is handled in UTC and never shifted.
const asDay = (iso) => new Date(`${iso.slice(0, 10)}T00:00:00Z`)

export const isSunday = (iso) => asDay(iso).getUTCDay() === 0

export const formatDay = (iso) =>
  new Intl.DateTimeFormat('en-GB', {
    weekday: 'short', day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC',
  }).format(asDay(iso))

export const today = (timeZone) =>
  new Intl.DateTimeFormat('en-CA', {
    year: 'numeric', month: '2-digit', day: '2-digit', timeZone,
  }).format(new Date())

export const formatMoment = (iso, timeZone) =>
  new Intl.DateTimeFormat('en-GB', {
    day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', timeZone,
  }).format(new Date(iso))
