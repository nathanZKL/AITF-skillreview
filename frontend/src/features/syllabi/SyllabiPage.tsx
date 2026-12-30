import { EmptyState } from "../../components/EmptyState";
import { Page } from "../../components/Page";

export function SyllabiPage() {
  return (
    <Page title="Syllabi" description="Course syllabi and the skills they teach.">
      <EmptyState title="This screen is not built yet.">
        <p>It will list uploaded syllabi and show which skills each one covers.</p>
      </EmptyState>
    </Page>
  );
}
