export type Stage = {
  number: number;
  name: string;
  purpose: string;
  links: { to: string; label: string }[];
};

export const STAGES: Stage[] = [
  {
    number: 1,
    name: "Evidence",
    purpose: "Upload syllabi and collect job postings, then rank the AI skills employers ask for against what courses teach.",
    links: [
      { to: "/syllabi", label: "Syllabi" },
      { to: "/skills", label: "Skills" },
    ],
  },
  {
    number: 2,
    name: "Specializations",
    purpose: "Turn the top-ranked skill gaps into specializations, then edit and confirm them.",
    links: [{ to: "/specializations", label: "Specializations" }],
  },
  {
    number: 3,
    name: "Content",
    purpose: "Generate lessons, videos and quizzes for a confirmed specialization, then review and approve them.",
    links: [{ to: "/content", label: "Content" }],
  },
  {
    number: 4,
    name: "Delivery",
    purpose: "Schedule approved content on delivery channels and record how each delivery went.",
    links: [{ to: "/delivery", label: "Delivery" }],
  },
];
