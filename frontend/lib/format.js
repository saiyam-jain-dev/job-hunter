export const PLATFORMS = {
  himalayas: "Himalayas", jobicy: "Jobicy", remotive: "Remotive", arbeitnow: "Arbeitnow", remoteok: "Remote OK",
  instahyre: "Instahyre", cutshort: "Cutshort", internshala: "Internshala", hasjob: "Hasjob", freshersworld: "Freshersworld",
  workingnomads: "Working Nomads", hnjobs: "YC / HN Jobs",
  greenhouse: "Greenhouse", lever: "Lever", ashby: "Ashby", workable: "Workable", recruitee: "Recruitee",
  pinpoint: "Pinpoint", breezy: "Breezy", personio: "Personio", smartrecruiters: "SmartRecruiters",
  bamboohr: "BambooHR", workday: "Workday", teamtailor: "Teamtailor", custom: "Company site", manual: "Manual posting",
  eightfold: "Eightfold", jibe: "Jibe", oraclecloud: "Oracle Cloud", softgarden: "Softgarden",
  jazzhr: "JazzHR", jobvite: "Jobvite", jobscore: "JobScore", icims: "iCIMS",
  successfactors: "SuccessFactors", join: "Join", recruiterbox: "Recruiterbox",
  paylocity: "Paylocity", paycom: "Paycom", ukg: "UKG", dayforce: "Dayforce",
  governmentjobs: "GovernmentJobs", phenom: "Phenom", cornerstone: "Cornerstone",
  crelate: "Crelate", gohire: "GoHire", comeet: "Comeet", taleo: "Taleo", usajobs: "USAJOBS",
};

export const APPLICATION_STATUSES = {
  prepared: "Prepared",
  applied: "Applied",
  interview: "Interview",
  offer: "Offer",
  rejected: "Rejected",
  withdrawn: "Withdrawn",
};

export const numberFormat = new Intl.NumberFormat();

export function platformName(value) {
  return PLATFORMS[value] || value || "Unknown";
}

export function formatCount(count, noun) {
  return `${numberFormat.format(count)} ${noun}${count === 1 ? "" : "s"}`;
}

export function formatDate(value) {
  if (!value) return "";
  const date = new Date(/^\d{4}-\d{2}-\d{2}$/.test(value) ? `${value}T00:00:00` : value);
  if (Number.isNaN(date.getTime())) return "";
  const withYear = date.getFullYear() !== new Date().getFullYear();
  return date.toLocaleDateString(undefined, {
    day: "numeric",
    month: "short",
    year: withYear ? "numeric" : undefined,
  });
}

export function formatDateTime(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleString(undefined, {
    day: "numeric",
    month: "short",
    hour: "numeric",
    minute: "2-digit",
  });
}

export function safeUrl(value) {
  if (!value) return "";
  try {
    const url = new URL(value);
    if (!["https:", "http:"].includes(url.protocol) || url.username || url.password) return "";
    if (url.hostname === "localhost" && url.pathname === "/manual") return "";
    return url.href;
  } catch {
    return "";
  }
}

export function mailAddress(value) {
  return String(value || "").replace(/[^A-Za-z0-9@._+-]/g, "");
}

const MONOGRAM_COLORS = [
  ["#e6ece1", "#32523e"], ["#efe5d6", "#754d2e"], ["#e4eae8", "#375954"],
  ["#eee5e3", "#734a47"], ["#e8e7ef", "#4c4a70"], ["#ecead8", "#59552c"],
];

export function companyMonogram(company) {
  const words = (company || "").match(/[\p{L}\p{N}]+/gu) || [];
  const letters = words.length > 1
    ? words.slice(0, 2).map((word) => [...word][0]).join("")
    : [...(words[0] || "?")].slice(0, 2).join("");
  const shade = [...letters].reduce((sum, letter) => sum + letter.codePointAt(0), 0) % MONOGRAM_COLORS.length;
  const [background, ink] = MONOGRAM_COLORS[shade];
  return { letters: letters.toUpperCase(), background, ink };
}

export function applicationStatusLabel(status) {
  return APPLICATION_STATUSES[status] || status || "";
}
