/* Shared fetch deadlines, including JSON bodies, for older Android WebViews. */
window.RemoteTransport = {
  async json(url, options = {}, timeout = 8000) {
    const controller =
      typeof AbortController === "function" ? new AbortController() : null;
    let timer;
    let expired = false;
    const operation = (async () => {
      const response = await fetch(url, {
        ...options,
        ...(controller ? { signal: controller.signal } : {}),
      });
      let data;
      try {
        data = await response.json();
      } catch (error) {
        if (expired) throw error;
        throw new Error("电脑返回了异常页面，请检查服务、地址或网络认证。");
      }
      return { response, data };
    })();
    try {
      return await Promise.race([
        operation,
        new Promise((resolve, reject) => {
          timer = setTimeout(() => {
            expired = true;
            if (controller) controller.abort();
            const error = new Error("连接超时，请检查网络与电脑服务。");
            error.name = "TimeoutError";
            reject(error);
          }, timeout);
        }),
      ]);
    } finally {
      clearTimeout(timer);
    }
  },
};
