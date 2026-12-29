package io.github.ynvbalu.claims.evals;

import com.fasterxml.jackson.databind.node.JsonNodeFactory;
import com.fasterxml.jackson.databind.node.ObjectNode;

import java.util.HashMap;
import java.util.List;
import java.util.Set;

import io.github.ynvbalu.claims.evals.JudgeInput.Source;
import io.github.ynvbalu.claims.evals.Judgment.Metric;

/** Only source names enter the schema. Shared definitions keep online requests under 4 KiB. */
final class JudgeSchema {
    private JudgeSchema() {}

    static ObjectNode build(Set<Source> available) {
        var schema = closedObject();
        var properties = schema.putObject("properties");
        var required = schema.putArray("required");
        var definitions = schema.putObject("$defs");
        definitions.set("none", rating(List.of()));
        var names = new HashMap<List<List<Source>>, String>();
        for (var metric : Metric.values()) {
            var citations = metric.citations(available);
            String name = citations.isEmpty() ? "none" : names.computeIfAbsent(citations, options -> {
                String id = "r" + names.size();
                var variants = definitions.putObject(id).putArray("anyOf");
                variants.add(rating(options));
                variants.addObject().put("$ref", "#/$defs/none");
                return id;
            });
            properties.putObject(metric.name()).put("$ref", "#/$defs/" + name);
            required.add(metric.name());
        }
        return schema;
    }

    private static ObjectNode rating(List<List<Source>> citations) {
        var rating = closedObject();
        rating.putArray("required").add("score").add("refs");
        var properties = rating.putObject("properties");
        var score = properties.putObject("score");
        var refs = properties.putObject("refs").put("type", "array");
        refs.putObject("items").put("type", "string");
        if (citations.isEmpty()) {
            score.put("type", "null");
            refs.put("maxItems", 0);
        } else {
            score.put("type", "integer").putArray("enum").add(0).add(1).add(2);
            var choices = refs.putArray("enum");
            for (var citation : citations) {
                var choice = choices.addArray();
                for (var source : citation) choice.add(source.name());
            }
        }
        return rating;
    }

    private static ObjectNode closedObject() {
        return JsonNodeFactory.instance.objectNode().put("type", "object").put("additionalProperties", false);
    }
}
