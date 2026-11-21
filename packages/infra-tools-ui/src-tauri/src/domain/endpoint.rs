use super::models::{Endpoint, Tool};

pub fn view(tool: &Tool, ready: bool) -> Endpoint {
    let url = tool.service.ui_url.trim().to_string();
    if url.is_empty() {
        return Endpoint {
            url,
            ready: false,
            kind: "none",
        };
    }
    Endpoint {
        url,
        ready,
        kind: "web",
    }
}
