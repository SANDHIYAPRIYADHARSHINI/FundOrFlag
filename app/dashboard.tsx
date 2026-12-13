import { createRoot } from "react-dom/client";
import Velaris from "@/components/ui/velaris";
import "@/styles/dashboard.css";

const mount = document.querySelector<HTMLElement>("#velaris-background");

if (mount) {
  createRoot(mount).render(
    <Velaris
      bg="#16102c"
      colors={["#3f3586", "#8860cf", "#6c5ac4", "#2d215e"]}
      className="velaris-backdrop"
      speed={0.8}
      grain={0.2}
      height="100%"
      motionControl={document.querySelector<HTMLElement>("#motion-control")}
    >
      <div aria-hidden="true" className="velaris-shade absolute inset-0" />
    </Velaris>,
  );
}
