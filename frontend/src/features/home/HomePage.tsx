import { Link } from "react-router-dom";
import { useAuth } from "../../app/auth";

export function HomePage() {
  const { user, signOut } = useAuth();
  if (!user) return null;

  return (
    <main>
      <p>Hello, {user.name}</p>
      <h2>Departments</h2>
      <ul>
        {user.departments.map((d) => (
          <li key={d.id}>{d.name}</li>
        ))}
      </ul>
      <Link to="/skills">Skills</Link>
      <Link to="/settings">Settings</Link>
      <button type="button" onClick={() => void signOut()}>Sign out</button>
    </main>
  );
}
