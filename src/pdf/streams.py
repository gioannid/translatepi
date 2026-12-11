"""Copy-on-write preparation for an instance-specific Form XObject edit."""

from pypdf.generic import ArrayObject, ContentStream, DecodedStreamObject, DictionaryObject, NameObject

from .parser import PdfExtractionError, _streams


def isolate_form(writer, page, path):
    """Return a writable stream for one invocation on a page in the writer.

    The operation indices are those in the extraction record for the original
    page. Indirect object numbers may change when the reader is cloned.
    """
    if not path or page.indirect_reference is None or page.indirect_reference.pdf is not writer:
        raise PdfExtractionError("A form invocation path and a page owned by the writer are required")
    streams = _streams(page)
    resources = page["/Resources"] if "/Resources" in page else DictionaryObject()
    parents = []
    for step in path:
        call = step.call
        if not 0 <= call.stream < len(streams):
            raise PdfExtractionError("Form invocation stream does not exist")
        stream = ContentStream(streams[call.stream], writer)
        if not 0 <= call.index < len(stream.operations):
            raise PdfExtractionError("Form invocation operator does not exist")
        operands, operator = stream.operations[call.index]
        if operator != b"Do" or call.operator != operator or list(operands) != [NameObject(step.name)]:
            raise PdfExtractionError("Form invocation does not match the extracted path")
        objects = resources["/XObject"] if "/XObject" in resources else {}
        target = objects.get(NameObject(step.name))
        form = target.get_object() if target is not None else None
        if form is None or form.get("/Subtype") != "/Form":
            raise PdfExtractionError("Form invocation target no longer exists")
        parents.append((stream, call, resources, objects))
        streams = [target]
        resources = form["/Resources"] if "/Resources" in form else resources

    isolated = _copy_form(form, form.get_data(), resources)
    child = writer._add_object(isolated)
    for level in range(len(parents) - 1, -1, -1):
        stream, call, resources, objects = parents[level]
        objects = DictionaryObject(objects)
        i = len(objects)
        while NameObject(f"/TPForm{i}") in objects:
            i += 1
        name = NameObject(f"/TPForm{i}")
        objects[name] = child
        resources = DictionaryObject(resources)
        resources[NameObject("/XObject")] = objects
        stream.operations[call.index] = ([name], b"Do")
        stream.operations = stream.operations
        if level:
            parent_stream, parent_call, _, parent_objects = parents[level - 1]
            original_name = parent_stream.operations[parent_call.index][0][0]
            original = parent_objects[original_name].get_object()
            child = writer._add_object(_copy_form(original, stream.get_data(), resources))
        else:
            page_streams = _streams(page)
            page_streams[call.stream] = writer._add_object(stream)
            page[NameObject("/Contents")] = ArrayObject(page_streams) if len(page_streams) > 1 else page_streams[0]
            page[NameObject("/Resources")] = resources
    return isolated


def _copy_form(form, data, resources):
    clone = DecodedStreamObject()
    clone.update({key: value for key, value in form.items()
                  if key not in {"/Length", "/Filter", "/DecodeParms", "/Resources"}})
    clone.set_data(data)
    clone[NameObject("/Resources")] = resources
    return clone
