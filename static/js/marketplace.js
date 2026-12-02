import { setupCarousel } from "./marketplace/carousel.js";
import { setupDrawer } from "./marketplace/drawer.js";
import { setupFavorites } from "./marketplace/favorites.js";
import { setupBrowse } from "./marketplace/browse.js?v=ai-search-notice-1";
import { setupHotspots } from "./marketplace/hotspots.js";
import { setupDashboardNavigation } from "./marketplace/dashboard.js?v=profile-nav-2";
import { setupSellerSettings } from "./marketplace/settings.js";
import { setupBuyerPickups } from "./marketplace/buyer.js?v=a3-1";
import { setupBundleStartLauncher } from "./bundles/start-launcher.js?v=a3-1";

setupCarousel();
setupHotspots();
setupDashboardNavigation();
setupSellerSettings();
setupBuyerPickups();
setupBundleStartLauncher();
if (document.querySelector("[data-marketplace]")) {
  const favorites = setupFavorites();
  const drawer = setupDrawer();
  setupBrowse({ drawer, favorites });
}
document.documentElement.classList.add("enhanced");
