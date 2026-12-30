import { EmptyState } from "../../components/EmptyState";
import { Page } from "../../components/Page";

export function ExportsPage() {
  return (
    <Page title="Exports" description="Files prepared for sharing.">
      <EmptyState title="This screen is not built yet.">
        <p>It will list the exports you can download.</p>
      </EmptyState>
    </Page>
  );
}
