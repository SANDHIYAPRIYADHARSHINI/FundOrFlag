import { createRoot } from "react-dom/client";
import Velaris from "@/components/ui/velaris";
import "@/styles/dashboard.css";

const mount = document.querySelector<HTMLElement>("#velaris-hero");

if (mount) {
  createRoot(mount).render(
    <Velaris
      bg="#1a1839"
      colors={["#3d348b", "#7358c4", "#6950a2", "#403085"]}
      speed={1.2}
      grain={0.2}
      height="100%"
      showMotionControl
    >
      <div aria-hidden="true" className="velaris-shade absolute inset-0" />
    </Velaris>,
  );
}
