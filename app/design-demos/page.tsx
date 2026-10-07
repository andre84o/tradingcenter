import { demoData } from "./sample-data";
import { SageGarden } from "./variants/sage-garden";

export default function DesignDemosPage() {
  return (
    <div className="min-h-screen bg-white text-slate-900">
      <SageGarden data={demoData} />
    </div>
  );
}
