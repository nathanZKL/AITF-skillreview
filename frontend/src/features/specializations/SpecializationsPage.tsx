import { EmptyState } from "../../components/EmptyState";
import { Page } from "../../components/Page";

export function SpecializationsPage() {
  return (
    <Page title="Specializations" description="Skill groups proposed for the department.">
      <EmptyState title="This screen is not built yet.">
        <p>It will list the proposed specializations and their review status.</p>
      </EmptyState>
    </Page>
  );
}
