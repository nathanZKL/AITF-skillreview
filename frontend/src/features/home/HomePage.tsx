import { Link } from "react-router-dom";
import { useAuth } from "../../app/auth";
import { useDepartment } from "../../app/department";
import { STAGES } from "../../app/stages";
import { Page } from "../../components/Page";

export function HomePage() {
  const { user } = useAuth();
  const { departments, departmentId, withDepartment } = useDepartment();
  if (!user) return null;

  return (
    <Page title={`Hello, ${user.name}`}>
      <section className="home-section">
        <h2>Departments</h2>
        <ul className="department-list">
          {departments.map((d) => (
            <li key={d.id}>
              <Link to={`/?department=${d.id}`} aria-current={d.id === departmentId ? "true" : undefined}>
                <span className="department-code">{d.code}</span>
                <span>{d.name}</span>
              </Link>
            </li>
          ))}
        </ul>
      </section>
      <section className="home-section">
        <h2>Stages</h2>
        <ol className="stage-list">
          {STAGES.map((stage) => (
            <li key={stage.number} className="stage-item">
              <span className="stage-marker" aria-hidden="true">
                {stage.number}
              </span>
              <div>
                <h3>{stage.name}</h3>
                <p>{stage.purpose}</p>
                <ul className="stage-links">
                  {stage.links.map((l) => (
                    <li key={l.to}>
                      <Link to={withDepartment(l.to)}>{l.label}</Link>
                    </li>
                  ))}
                </ul>
              </div>
            </li>
          ))}
        </ol>
      </section>
    </Page>
  );
}
