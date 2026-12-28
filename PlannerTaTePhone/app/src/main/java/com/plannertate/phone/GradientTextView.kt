package com.plannertate.phone

import android.content.Context
import android.graphics.LinearGradient
import android.graphics.Shader
import android.util.AttributeSet
import androidx.appcompat.widget.AppCompatTextView

/**
 * Текст с градиентной заливкой — как «Te» в названии PlannerTaTe в веб-панели
 * (linear-gradient(96deg, #2aabee 0%, #229ed9 100%)).
 * Шейдер задаётся по фактической ширине вида: до первой раскладки ширина неизвестна,
 * поэтому пересчитываем его в onSizeChanged.
 */
class GradientTextView @JvmOverloads constructor(
    ctx: Context, attrs: AttributeSet? = null, defStyle: Int = android.R.attr.textViewStyle
) : AppCompatTextView(ctx, attrs, defStyle) {

    var startColor: Int = 0xFF2AABEE.toInt()
    var endColor: Int = 0xFF229ED9.toInt()

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        super.onSizeChanged(w, h, oldw, oldh)
        if (w > 0) paint.shader = LinearGradient(0f, 0f, w.toFloat(), 0f, startColor, endColor, Shader.TileMode.CLAMP)
    }
}
