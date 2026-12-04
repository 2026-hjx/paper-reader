/**
 * Process-lived cache of ingested documents, keyed by a content-addressed docId.
 *
 * The canonical tool value carries the full Markdown, but a paper easily exceeds
 * the model-visible budget; later tools (summarize_for_reading) read the complete
 * document from here by docId instead of asking the model to repeat it.
 */

const MAX_DOCS = 8;

/** @type {Map<string, object>} */
const documents = new Map();

export function rememberDocument(doc) {
  documents.delete(doc.docId);
  documents.set(doc.docId, doc);
  while (documents.size > MAX_DOCS) {
    const oldest = documents.keys().next().value;
    documents.delete(oldest);
  }
  return doc;
}

export function recallDocument(docId) {
  return documents.get(docId);
}

export function forgetDocument(docId) {
  documents.delete(docId);
}

export function cachedDocumentIds() {
  return [...documents.keys()];
}
