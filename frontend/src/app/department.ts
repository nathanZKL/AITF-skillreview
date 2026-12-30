import { useSearchParams } from "react-router-dom";
import { useAuth } from "./auth";

export function useDepartment() {
  const { user } = useAuth();
  const [params, setParams] = useSearchParams();
  const departments = user?.departments ?? [];
  const raw = params.get("department");
  const fromUrl = raw === null ? undefined : departments.find((d) => d.id === Number(raw));
  const department = fromUrl ?? departments[0];

  const setDepartment = (id: number) =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.set("department", String(id));
        return next;
      },
      { replace: true },
    );

  // Only a department the URL already carries is passed on, so plain links stay plain.
  const withDepartment = (path: string) =>
    fromUrl ? `${path}${path.includes("?") ? "&" : "?"}department=${fromUrl.id}` : path;

  return { departments, department, departmentId: department?.id, setDepartment, withDepartment };
}
