const {text, background, hover, quiet, frame} = DIAGRAM_COLORS;
mermaid.initialize({
  startOnLoad:false, securityLevel:"strict", suppressErrorRendering:true, theme:"base", htmlLabels:false,
  secure:[...Object.keys(mermaid.mermaidAPI.getConfig()), "htmlLabels", "dompurifyConfig", "altFontFamily", "wrap"],
  themeVariables:{darkMode:true, background, fontFamily:'"Segoe UI",system-ui,sans-serif', fontSize:"14px",
    primaryColor:hover, primaryBorderColor:"#3A5270", primaryTextColor:text, lineColor:quiet, textColor:text,
    secondaryColor:hover, tertiaryColor:background, edgeLabelBackground:background, clusterBkg:background, clusterBorder:frame},
  flowchart:{useMaxWidth:false, nodeSpacing:28, rankSpacing:36, padding:12, wrappingWidth:150},
});
parent.postMessage({ready:true}, "*");
window.addEventListener("message", async ({source, origin, data}) => {
  if (source !== parent || origin === "null" || typeof data?.source !== "string") return;
  const bench = document.body.appendChild(document.createElement("div"));
  let answer = {id:data.id};
  try {
    const {svg} = await mermaid.render("diagram-" + data.id, data.source, bench);
    const picture = new DOMParser().parseFromString(svg, "image/svg+xml").documentElement;
    for (const link of picture.querySelectorAll("a")) {
      link.removeAttribute("href");
      link.removeAttributeNS("http://www.w3.org/1999/xlink", "href");
    }
    answer = {id:data.id, svg:new XMLSerializer().serializeToString(picture), width:Math.ceil(picture.viewBox.baseVal.width)};
  } catch {
    // A reply with no picture leaves the source visible.
  } finally {
    bench.remove();
  }
  parent.postMessage(answer, origin);
});
