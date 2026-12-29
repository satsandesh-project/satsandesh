// Shows the monitor's alerts on this device, also when the console is not open.
self.addEventListener("push", (event) => {
  let alert = { title: "[SatSandesh] Alert", body: "Open the console to see it." };
  try {
    alert = Object.assign(alert, event.data.json());
  } catch (error) {
    // A message that cannot be read is still worth showing.
  }
  event.waitUntil(
    self.registration.showNotification(alert.title, {
      body: alert.body,
      tag: alert.tag,
      renotify: Boolean(alert.tag),
    }),
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  // Always a page of this console, whatever the message said.
  event.waitUntil(self.clients.openWindow("/incidents"));
});
