# Hour bands

Fee bands for the kiln club.

```text
band 1 = ROUND(goal * 0.85, 0)
band 2 = ROUND(goal, 0)
band 2 = ROUND(goal + 2000, 0)
         when 4000 <= goal <= 12000
       = ROUND(goal * 1.15, 0)
         otherwise
```
