#version 440
// Hairlines that rise over a word and move out of the way of the pointer. All of it is one
// height map: each line follows the points of equal height.
layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;
layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    vec2 size;
    float gap;
    vec2 pointer;
    float pull;
    float rise;       // 0 flat, 1 the word stands up
    float sweep;      // 0..1, the wave of the first second
    vec4 word;        // where the word is: x, y, width, height
    vec4 color;
    vec4 bright;
};
layout(binding = 1) uniform sampler2D source;

float high(vec2 at) {
    vec2 w = (at - word.xy) / word.zw;
    float here = all(greaterThan(w, vec2(0.0))) && all(lessThan(w, vec2(1.0))) ? texture(source, w).a : 0.0;
    float front = sweep * 1.5 - 0.25;
    return here * rise * (1.0 - smoothstep(front - 0.10, front + 0.10, at.x / size.x));
}

// Counts the lines from the top. A line runs wherever this is a whole number.
float field(vec2 at) {
    vec2 q = (at - pointer) / vec2(120.0, 96.0);
    // Stretches the space around the pointer. Below 1, or lines would close into loops.
    float push = pull * 0.62 * 96.0 * q.y * exp(-dot(q, q));
    float front = sweep * 1.5 - 0.25;
    float d = (at.x / size.x - front) / 0.10;
    float wave = 9.0 * (1.0 - sweep) * exp(-d * d);
    return (at.y + high(at) * gap * 0.92 - push + wave) / gap;
}

void main() {
    vec2 at = qt_TexCoord0 * size;
    float f = field(at);
    // The slope, measured on both sides. The built-in derivatives work in blocks of 2 by 2
    // pixels, and that shows as dots along steep lines.
    vec2 slope = 0.5 * vec2(field(at + vec2(1.0, 0.0)) - field(at - vec2(1.0, 0.0)),
                            field(at + vec2(0.0, 1.0)) - field(at - vec2(0.0, 1.0)));
    float width = max(length(slope), 1e-4);
    float lit = high(at);
    float from = abs(fract(f - 0.5) - 0.5) / width;      // distance to the nearest line
    float line = 1.0 - smoothstep(0.3, 1.2 + 0.5 * lit, from);
    line *= 1.0 - 0.8 * smoothstep(0.28, 0.60, width);   // too steep to draw cleanly: let it go
    vec2 q = (at - pointer) / vec2(120.0, 96.0);
    float close = pull * exp(-dot(q, q) * 0.8);
    vec4 c = mix(color, bright, clamp(lit * 0.92 + close * 0.45, 0.0, 1.0));
    float side = smoothstep(0.0, 0.05, qt_TexCoord0.x) * (1.0 - smoothstep(0.95, 1.0, qt_TexCoord0.x));
    fragColor = vec4(c.rgb, 1.0) * (line * c.a * mix(0.35, 1.0, side) * qt_Opacity);
}
