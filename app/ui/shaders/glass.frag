#version 440
// Frosted glass with a thick, rounded edge. What lies behind arrives already blurred. In the
// middle it passes straight through; near the rim it is bent inwards like in a real lens.
layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;
layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    vec2 size;        // of this item, shadow margin included
    float margin;     // room for the shadow around the glass
    float radius;
    float edge;       // how wide the curved rim is
    float bend;       // how far it moves what is behind it
    float shade;      // strength of the shadow
    float shine;      // strength of the bright rim
    vec4 tint;
    vec4 shadow;
    vec4 under;       // the page, where nothing else is behind the glass
    vec2 light;       // where the pointer is, for the glint
    float glow;
};
layout(binding = 1) uniform sampler2D source;

float box(vec2 p, vec2 half_, float r) {
    vec2 q = abs(p) - half_ + r;
    return min(max(q.x, q.y), 0.0) + length(max(q, 0.0)) - r;
}

float grain(vec2 p) {
    return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453) - 0.5;
}

void main() {
    vec2 at = qt_TexCoord0 * size;
    vec2 half_ = size * 0.5 - margin;
    vec2 p = at - size * 0.5;
    float r = min(radius, min(half_.x, half_.y));
    float d = box(p, half_, r);
    float inside = clamp(0.5 - d, 0.0, 1.0);

    // the shadow falls a little downwards and stays outside the glass
    float s = box(p - vec2(0.0, margin * 0.22), half_, r);
    float fall = margin > 0.0 ? clamp(1.0 - s / (margin * 0.78), 0.0, 1.0) : 0.0;
    vec4 dark = vec4(shadow.rgb, 1.0) * (fall * fall * shade * (1.0 - inside));

    vec2 n = normalize(vec2(box(p + vec2(1, 0), half_, r) - box(p - vec2(1, 0), half_, r),
                            box(p + vec2(0, 1), half_, r) - box(p - vec2(0, 1), half_, r)) + 1e-5);
    float e = edge > 0.0 ? clamp(1.0 + d / edge, 0.0, 1.0) : 0.0;
    float lens = 1.0 - sqrt(max(0.0, 1.0 - e * e));      // a quarter circle: flat, then steep
    vec2 inner = half_ * 2.0;
    vec2 uv = (at - margin) / inner;
    vec2 off = -n * lens * bend / inner;
    vec3 c = vec3(texture(source, clamp(uv + off * 0.94, 0.0, 1.0)).r,
                  texture(source, clamp(uv + off, 0.0, 1.0)).g,
                  texture(source, clamp(uv + off * 1.06, 0.0, 1.0)).b);
    c += under.rgb * (1.0 - texture(source, clamp(uv + off, 0.0, 1.0)).a);
    vec4 dye = tint * (1.0 - 0.35 * lens);               // Qt hands colours over premultiplied
    c = c * (1.0 - dye.a) + dye.rgb;

    // light from the top left, a weaker one from the bottom right, and a glint near the pointer
    float line = smoothstep(-1.6, -0.5, d);
    float up = dot(n, normalize(vec2(-0.45, -1.0)));
    float rim = line * (0.30 + 0.70 * max(up, 0.0) + 0.30 * max(-up, 0.0));
    float near = glow * exp(-pow(distance(at, light) / 90.0, 2.0));
    c += shine * (rim * (1.0 + 1.6 * near) + 0.10 * near * e);
    c += grain(at) * 0.012;                              // no bands in the soft parts

    vec4 glass = vec4(clamp(c, 0.0, 1.0), 1.0) * inside;
    fragColor = (glass + dark) * qt_Opacity;
}
