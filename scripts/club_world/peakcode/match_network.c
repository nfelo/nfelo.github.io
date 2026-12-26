/* Rolling, observed club-opponent graph. Each distinct pair is one undirected edge. */
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    int32_t *items, *pos, *count;
    int size;
} Active;

static void adjust(Active *s, int pair, int step, int *changed) {
    int before = s->count[pair];
    s->count[pair] += step;
    if (before == 0) {
        s->pos[pair] = s->size;
        s->items[s->size++] = pair;
        *changed = 1;
    } else if (s->count[pair] == 0) {
        int slot = s->pos[pair], last = s->items[--s->size];
        s->items[slot] = last;
        s->pos[last] = slot;
        *changed = 1;
    }
}

/* Dated support for a common world comparison; indices are validated by the caller. */
int world_support(int n, int pairs, int games, int dates, int window,
                  const int32_t *left, const int32_t *right, const int32_t *game_days,
                  const int32_t *match_pair, const uint8_t *interregional,
                  const int32_t *days, uint8_t *out) {
    if (n <= 0 || pairs <= 0 || games < 0 || dates < 0 || window <= 0) return -1;
    const size_t stride = ((size_t)n + 7) / 8;
    int32_t *nodes = calloc((size_t)n * 9, sizeof(*nodes));
    int32_t *edges = calloc((size_t)pairs * 10, sizeof(*edges));
    uint8_t *qualifies = calloc(n, sizeof(*qualifies));
    if (!nodes || !edges || !qualifies) {
        free(nodes); free(edges); free(qualifies);
        return -1;
    }
    int32_t *head=nodes, *entered=head+n, *low=entered+n, *parent=low+n;
    int32_t *parent_arc=parent+n, *order=parent_arc+n, *stack=order+n;
    int32_t *label=stack+n, *size=label+n;
    int32_t *to=edges, *next=to+2*pairs, *lists=next+2*pairs;
    Active all = {lists, lists+pairs, lists+2*pairs, 0};
    Active bridges = {lists+3*pairs, lists+4*pairs, lists+5*pairs, 0};
    int start=0, stop=0;
    for (int d=0; d<dates; ++d) {
        int changed=0;
        while (stop<games && game_days[stop]<=days[d]) {
            int p=match_pair[stop];
            adjust(&all, p, 1, &changed);
            if (interregional[stop]) adjust(&bridges, p, 1, &changed);
            ++stop;
        }
        while (start<stop && game_days[start]<=days[d]-window) {
            int p=match_pair[start];
            adjust(&all, p, -1, &changed);
            if (interregional[start]) adjust(&bridges, p, -1, &changed);
            ++start;
        }
        uint8_t *row = out + (size_t)d * stride;
        if (d && !changed) { memcpy(row, row-stride, stride); continue; }
        memset(row, 0, stride);
        if (bridges.size<2) continue;
        /* If every interregional tie shares a club, none can corroborate another. */
        int disjoint=0;
        for (int i=0; i<bridges.size && !disjoint; ++i) {
            int p=bridges.items[i];
            for (int j=0; j<i; ++j) {
                int q=bridges.items[j];
                if (left[p]!=left[q] && left[p]!=right[q] && right[p]!=left[q] && right[p]!=right[q]) {
                    disjoint=1; break;
                }
            }
        }
        if (!disjoint) continue;
        memset(head, -1, (size_t)n * sizeof(*head));
        memset(entered, 0, (size_t)n * sizeof(*entered));
        for (int i=0; i<all.size; ++i) {
            int p=all.items[i], a=left[p], b=right[p], k=2*i;
            to[k]=b; next[k]=head[a]; head[a]=k;
            to[k+1]=a; next[k+1]=head[b]; head[b]=k+1;
        }
        /* Low-link DFS identifies every pairing whose removal disconnects the graph. */
        int seen=0;
        for (int root=0; root<n; ++root) {
            if (entered[root] || head[root]<0) continue;
            int depth=0;
            parent[root]=parent_arc[root]=-1;
            stack[depth++]=root; order[seen]=root; entered[root]=low[root]=++seen;
            while (depth) {
                int v=stack[depth-1], k=head[v];
                if (k<0) {
                    --depth;
                    int p=parent[v];
                    if (p>=0 && low[v]<low[p]) low[p]=low[v];
                    continue;
                }
                head[v]=next[k];
                if (k==parent_arc[v]) continue;
                int w=to[k];
                if (!entered[w]) {
                    parent[w]=v; parent_arc[w]=k^1;
                    stack[depth++]=w; order[seen]=w; entered[w]=low[w]=++seen;
                } else if (entered[w]<low[v]) {
                    low[v]=entered[w];
                }
            }
        }
        memset(size, 0, (size_t)n * sizeof(*size));
        memset(qualifies, 0, n);
        for (int i=0; i<seen; ++i) {
            int v=order[i], p=parent[v];
            label[v]=(p<0 || low[v]>entered[p]) ? v : label[p];
            ++size[label[v]];
        }
        for (int i=0; i<bridges.size; ++i) {
            int p=bridges.items[i], block=label[left[p]];
            if (qualifies[block] || label[right[p]]!=block) continue;
            for (int j=0; j<i; ++j) {
                int q=bridges.items[j];
                if (label[left[q]]!=block || label[right[q]]!=block) continue;
                if (left[p]!=left[q] && left[p]!=right[q] && right[p]!=left[q] && right[p]!=right[q]) {
                    qualifies[block]=1; break;
                }
            }
        }
        int biggest=-1;
        /* A DFS root of a block need not be its smallest ID. Scan club order for deterministic ties. */
        for (int v=0; v<n; ++v) {
            if (!entered[v]) continue;
            int block=label[v];
            /* Choose the largest robust block before checking international evidence.
               A smaller block must not replace the benchmark when the largest fails. */
            if (biggest<0 || size[block]>size[biggest]) biggest=block;
        }
        if (biggest>=0 && qualifies[biggest])
            for (int i=0; i<seen; ++i) {
                int v=order[i];
                if (label[v]==biggest) row[v>>3] |= (uint8_t)(1u << (v & 7));
            }
    }
    free(nodes); free(edges); free(qualifies);
    return 0;
}
