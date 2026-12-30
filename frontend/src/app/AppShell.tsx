import { Link, NavLink, Outlet } from "react-router-dom";
import { useAuth } from "./auth";
import { useDepartment } from "./department";
import { STAGES } from "./stages";

export function AppShell() {
  const { user, signOut } = useAuth();
  const { withDepartment } = useDepartment();

  const item = (to: string, label: string) => (
    <li key={to}>
      <NavLink to={withDepartment(to)} end={to === "/"}>
        {label}
      </NavLink>
    </li>
  );

  return (
    <div className="shell">
      <a className="skip-link" href="#main">
        Skip to content
      </a>
      <nav aria-label="Main" className="sidebar">
        <Link to={withDepartment("/")} className="brand">
          AITF Skill Review
        </Link>
        <ul className="nav-list">{item("/", "Home")}</ul>
        <ol className="route">
          {STAGES.map((stage) => (
            <li key={stage.number} className="nav-group stage">
              <h2 className="nav-heading">
                <span className="stage-marker" aria-hidden="true">
                  {stage.number}
                </span>
                {stage.name}
              </h2>
              <ul className="nav-list">{stage.links.map((l) => item(l.to, l.label))}</ul>
            </li>
          ))}
        </ol>
        <section className="nav-group">
          <h2 className="nav-heading">Records</h2>
          <ul className="nav-list">
            {item("/exports", "Exports")}
            {item("/history", "History")}
          </ul>
        </section>
        <div className="sidebar-footer">
          <ul className="nav-list">{item("/settings", "Settings")}</ul>
          <p className="user-name">{user?.name}</p>
          <button type="button" onClick={() => void signOut()}>
            Sign out
          </button>
        </div>
      </nav>
      <Outlet />
    </div>
  );
}
