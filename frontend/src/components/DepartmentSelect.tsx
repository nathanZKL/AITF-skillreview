import { useDepartment } from "../app/department";

export function DepartmentSelect() {
  const { departments, departmentId, setDepartment } = useDepartment();
  return (
    <label className="department-select">
      Department{" "}
      <select value={departmentId} onChange={(e) => setDepartment(Number(e.target.value))}>
        {departments.map((d) => (
          <option key={d.id} value={d.id}>
            {d.code} - {d.name}
          </option>
        ))}
      </select>
    </label>
  );
}
