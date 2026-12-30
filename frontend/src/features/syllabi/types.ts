export type SyllabusStatus = "uploaded" | "parsing" | "needs_course" | "indexed" | "failed";

export type Course = { id: number; department: number; code: string; title: string; version: number };

export type Syllabus = {
  id: number;
  department: number;
  course: { id: number; code: string; title: string } | null;
  filename: string;
  term: string;
  sha256: string;
  size: number;
  status: SyllabusStatus;
  message: string;
  is_current: boolean;
  uploaded_by: string | null;
  uploaded_at: string;
  job: number | null;
  passage_count: number;
  version: number;
};

export type SyllabusDetail = Syllabus & { text: string };
