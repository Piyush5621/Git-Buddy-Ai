import { useEffect, useRef } from "react";

export default function DiffViewer({ filename, patch, activeLine, activeEndLine, issues = [] }) {
  const activeLineRef = useRef(null);
  const lines = (patch || "").split("\n");
  const endLine = activeEndLine && activeEndLine >= activeLine ? activeEndLine : activeLine;

  const issueLines = new Map();
  issues.forEach((iss) => {
    if (iss.line) issueLines.set(iss.line, iss.severity);
  });

  useEffect(() => {
    if (activeLineRef.current) {
      const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      activeLineRef.current.scrollIntoView({
        behavior: reduceMotion ? "auto" : "smooth",
        block: "center",
      });
    }
  }, [activeLine, activeEndLine, patch]);

  let oldLineCounter = 0;
  let newLineCounter = 0;

  return (
    <div className="diff-viewer">
      <div className="diff-header">
        <span className="diff-filename">{filename || "Patch"}</span>
      </div>
      <div className="diff-content">
        {lines.map((line, idx) => {
          let lineType = "context";
          let oldLn = "";
          let newLn = "";

          if (line.startsWith("@@")) {
            lineType = "hunk";
            const match = line.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/);
            if (match) {
              oldLineCounter = parseInt(match[1], 10) - 1;
              newLineCounter = parseInt(match[2], 10) - 1;
            }
          } else if (line.startsWith("+")) {
            lineType = "added";
            newLineCounter += 1;
            newLn = newLineCounter;
          } else if (line.startsWith("-")) {
            lineType = "deleted";
            oldLineCounter += 1;
            oldLn = oldLineCounter;
          } else if (line.startsWith(" ")) {
            oldLineCounter += 1;
            newLineCounter += 1;
            oldLn = oldLineCounter;
            newLn = newLineCounter;
          }

          const inActiveRange =
            activeLine &&
            lineType === "added" &&
            typeof newLn === "number" &&
            newLn >= activeLine &&
            newLn <= endLine;
          const isFirstActive = inActiveRange && newLn === activeLine;
          const sev = typeof newLn === "number" && lineType === "added" ? issueLines.get(newLn) : null;

          return (
            <div
              key={idx}
              ref={isFirstActive ? activeLineRef : null}
              className={`diff-line diff-${lineType} ${sev ? `sev-${sev}` : ""} ${inActiveRange ? "is-highlighted" : ""}`}
            >
              <span className="diff-ln">{oldLn}</span>
              <span className="diff-ln">{newLn}</span>
              <span className="diff-marker">{line[0] === "+" || line[0] === "-" ? line[0] : " "}</span>
              <span className="diff-text">{(lineType === "hunk" ? line : line.substring(1)) || " "}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
}
