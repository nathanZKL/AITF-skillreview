import { useParams } from "react-router-dom";
import { EmptyState } from "../../components/EmptyState";
import { Page } from "../../components/Page";

export function SpecializationPage() {
  const { id } = useParams();
  return (
    <Page title={`Specialization ${id}`} description="One proposed specialization.">
      <EmptyState title="This screen is not built yet.">
        <p>It will show the skills in this specialization and let you review it.</p>
      </EmptyState>
    </Page>
  );
}
